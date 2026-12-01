import unittest
from unittest.mock import Mock, call

from worker_attempt import Attempt, UsageSource, launch, record_acceptance, submit_once


class WorkerAttemptTests(unittest.TestCase):
    def test_denial_stops_before_model_call(self):
        dispatch = Mock(side_effect=[True, PermissionError("403")])
        run, save = Mock(), Mock()
        result = launch("attempt-1", "owner/repo", ["read_pr", "update_file"],
                        probe=dispatch, save=save, run=run)

        self.assertEqual(dispatch.call_args_list, [
            call("owner/repo", "read_pr"),
            call("owner/repo", "update_file"),
        ])
        self.assertEqual(run.call_count, 0)
        self.assertEqual(result, Attempt("attempt-1", None, "preflight_blocked",
                                         UsageSource.NO_MODEL_CALL))
        save.assert_called_once_with(result)

    def test_inconclusive_permission_stops_before_model_call(self):
        dispatch, run, save = Mock(return_value=None), Mock(), Mock()
        result = launch("a1", "owner/repo", ["update_file"], probe=dispatch,
                        save=save, run=run)
        self.assertEqual(result.status, "preflight_blocked")
        self.assertEqual(run.call_count, 0)
        save.assert_called_once_with(result)

    def test_receipt_uses_observed_model_and_qualified_source(self):
        trace = Mock()
        receipt = Attempt("a1", "reported-model", "timed_out", UsageSource.SHARED_SUBSCRIPTION)
        trace.probe.return_value = True
        trace.run.return_value = receipt

        self.assertIs(launch("a1", "owner/repo", ["read_pr"], probe=trace.probe,
                             save=trace.save, run=trace.run), receipt)
        self.assertEqual(trace.mock_calls, [
            call.probe("owner/repo", "read_pr"),
            call.save(Attempt("a1", None, "starting", UsageSource.UNAVAILABLE)),
            call.run("a1"),
            call.save(receipt),
        ])

    def test_lost_acknowledgement_is_recovered_by_reading_same_key(self):
        assignments = {}

        def deliver(key):
            assignments[key] = "assignment-1"
            raise TimeoutError("acknowledgement lost")

        submit = Mock(side_effect=deliver)
        read = Mock(side_effect=assignments.get)
        self.assertEqual(submit_once("key", submit=submit, read=read), "assignment-1")
        self.assertEqual(read.call_args_list, [call("key"), call("key")])
        self.assertEqual(submit_once("key", submit=submit, read=read), "assignment-1")
        submit.assert_called_once_with("key")

    def test_absence_after_timeout_does_not_send_again(self):
        submit = Mock(side_effect=TimeoutError)
        with self.assertRaises(TimeoutError):
            submit_once("key", submit=submit, read=lambda _: None)
        submit.assert_called_once_with("key")

    def test_acceptance_is_written_only_to_authorized_origin(self):
        publish = Mock()
        receipt = Attempt("a1", "observed", "accepted", UsageSource.WORKER_TELEMETRY)
        with self.assertRaises(PermissionError):
            record_acceptance("different-chat", receipt, allowed_origin="origin", publish=publish)
        publish.assert_not_called()
        record_acceptance("origin", receipt, allowed_origin="origin", publish=publish)
        publish.assert_called_once_with("origin", receipt)


if __name__ == "__main__":
    unittest.main()
