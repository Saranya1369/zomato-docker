from unittest import TestCase, mock

from worker import run


class LauncherTests(TestCase):
    def test_starts_scraping_worker_and_stops_if_it_exits(self):
        scraping = mock.Mock()
        scraping.poll.return_value = 2
        with mock.patch.object(run.subprocess, "Popen", side_effect=[scraping]) as popen, \
                mock.patch.object(run.signal, "signal"):
            self.assertEqual(run.supervise(run.commands()), 2)
        self.assertEqual(popen.call_count, 1)
        self.assertIn(f"--queues={run.QUEUE_NAME}", popen.call_args_list[0].args[0])
        self.assertIn("--pool=solo", popen.call_args_list[0].args[0])
        self.assertIn("--concurrency=1", popen.call_args_list[0].args[0])
        scraping.wait.assert_called_once()

    def test_no_dispatcher_or_beat_components(self):
        self.assertEqual([name for name, _ in run.commands()], ["scraping"])
        self.assertEqual([name for name, _ in run.worker_only_commands()], ["scraping"])

    def test_partial_startup_failure_stops_started_children(self):
        scraping = mock.Mock()
        scraping.poll.return_value = None
        with mock.patch.object(run.subprocess, "Popen", side_effect=OSError("cannot start")), \
                mock.patch.object(run.signal, "signal"):
            with self.assertRaises(OSError):
                run.supervise(run.commands())
