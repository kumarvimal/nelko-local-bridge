from contextlib import redirect_stdout
import io
import os
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, call, patch

try:
    import invoke
    import psutil
except ModuleNotFoundError:
    invoke = psutil = None
    tasks = project_tasks = None
else:
    from _stool import bridge as tasks
    from _stool import project as project_tasks


@unittest.skipIf(tasks is None, "Development task tests need invoke and psutil")
class ServerTaskTests(unittest.TestCase):
    def test_command_identification_requires_a_bridge_start_command(self):
        for arguments in (["nelko-bridge", "start"],
                          ["/venv/bin/python3.12", "/venv/bin/nelko-bridge", "start"],
                          ["python", "-u", "-m", "nelko_local_bridge", "start", "--port", "8765"]):
            with self.subTest(arguments=arguments):
                self.assertTrue(tasks.is_bridge_command(arguments))
        for arguments in ([], ["python", "-m", "http.server"],
                          ["python", "-c", "nelko-bridge start"], ["node", "nelko-bridge", "start"],
                          ["nelko-bridge", "print", "--text", "start"], ["nelko-bridge", "status"]):
            with self.subTest(arguments=arguments):
                self.assertFalse(tasks.is_bridge_command(arguments))

    def test_force_stops_before_starting_and_forwards_connection_settings(self):
        events = MagicMock()
        with patch.object(tasks, "stop_bridges", events.stop), patch.object(tasks, "run", events.run), \
             patch("pathlib.Path.is_file", return_value=True):
            tasks.start.body(invoke.Context(), force=True, host="127.0.0.1", port=9001,
                             state_file="/tmp/custom-state.json")
        self.assertEqual(events.mock_calls, [
            call.stop(9001), call.run([tasks.ROOT / "start.sh", "--host", "127.0.0.1", "--port", 9001,
                                      "--state-file", "/tmp/custom-state.json"])])

    def test_normal_start_never_stops_existing_processes(self):
        with patch.object(tasks, "stop_bridges") as stop, patch.object(tasks, "run") as run, \
             patch("pathlib.Path.is_file", return_value=True):
            tasks.start.body(invoke.Context())
        stop.assert_not_called()
        run.assert_called_once()

    def test_invalid_port_or_missing_installation_cannot_stop_processes(self):
        for port, installed in [(0, True), (65536, True), (8765, False)]:
            with self.subTest(port=port, installed=installed), \
                 patch("pathlib.Path.is_file", return_value=installed), \
                 patch.object(tasks, "stop_bridges") as stop, patch.object(tasks, "run") as run:
                with self.assertRaises(invoke.Exit):
                    tasks.start.body(invoke.Context(), force=True, port=port)
                stop.assert_not_called()
                run.assert_not_called()

    def test_every_listener_is_checked_before_any_process_is_stopped(self):
        matching = MagicMock(pid=101)
        matching.uids.return_value = SimpleNamespace(real=os.getuid())
        matching.cmdline.return_value = ["nelko-bridge", "start"]
        other = MagicMock(pid=102)
        other.uids.return_value = SimpleNamespace(real=os.getuid())
        other.cmdline.return_value = ["python", "-m", "http.server"]
        with patch.object(tasks, "listeners", return_value=[101, 102]), \
             patch.object(psutil, "Process", side_effect=[matching, other]):
            with self.assertRaisesRegex(invoke.Exit, "not your Nelko bridge"):
                tasks.stop_bridges(8765)
        matching.terminate.assert_not_called()
        other.terminate.assert_not_called()

    def test_another_users_bridge_is_not_stopped(self):
        process = MagicMock(pid=101)
        process.uids.return_value = SimpleNamespace(real=os.getuid() + 1)
        with patch.object(tasks, "listeners", return_value=[101]), \
             patch.object(psutil, "Process", return_value=process):
            with self.assertRaises(invoke.Exit):
                tasks.stop_bridges(8765)
        process.terminate.assert_not_called()

    def test_uninspectable_process_is_not_stopped(self):
        process = MagicMock(pid=101)
        process.uids.side_effect = psutil.AccessDenied(101)
        with patch.object(tasks, "listeners", return_value=[101]), \
             patch.object(psutil, "Process", return_value=process):
            with self.assertRaisesRegex(invoke.Exit, "Cannot inspect"):
                tasks.stop_bridges(8765)
        process.terminate.assert_not_called()

    def test_bridge_is_terminated_and_port_rechecked_before_returning(self):
        process = MagicMock(pid=101)
        process.uids.return_value = SimpleNamespace(real=os.getuid())
        process.cmdline.return_value = ["python", "-m", "nelko_local_bridge", "start"]
        with patch.object(tasks, "listeners", side_effect=[[101], []]) as listeners, \
             patch.object(psutil, "Process", return_value=process), \
             patch.object(psutil, "wait_procs", return_value=([process], [])) as wait, \
             redirect_stdout(io.StringIO()):
            tasks.stop_bridges(8765)
        process.create_time.assert_called_once()
        process.terminate.assert_called_once()
        wait.assert_called_once_with([process], timeout=5)
        self.assertEqual(listeners.call_count, 2)

    def test_timeout_prevents_replacement_start(self):
        process = MagicMock(pid=101)
        process.uids.return_value = SimpleNamespace(real=os.getuid())
        process.cmdline.return_value = ["nelko-bridge", "start"]
        with patch.object(tasks, "listeners", return_value=[101]), \
             patch.object(psutil, "Process", return_value=process), \
             patch.object(psutil, "wait_procs", return_value=([], [process])), \
             patch("pathlib.Path.is_file", return_value=True), patch.object(tasks, "run") as run, \
             redirect_stdout(io.StringIO()):
            with self.assertRaisesRegex(invoke.Exit, "did not stop"):
                tasks.start.body(invoke.Context(), force=True)
        run.assert_not_called()


@unittest.skipIf(project_tasks is None, "Development task tests need invoke")
class ProjectSetupTests(unittest.TestCase):
    def test_setup_supports_the_selected_installer(self):
        executable = Path("/tmp/nelko-test/.venv/bin/python")
        commands = {
            "pip": [executable, "-m", "pip", "install", "-e", ".[dev]"],
            "uv": ["uv", "pip", "install", "--python", executable, "-e", ".[dev]"],
        }
        for installer, expected in commands.items():
            with self.subTest(installer=installer), \
                 patch.object(project_tasks, "python", return_value=executable), \
                 patch.object(project_tasks, "run") as run:
                project_tasks.setup.body(invoke.Context(), installer=installer)
                run.assert_called_once_with(expected)

    def test_invalid_installer_cannot_run_a_command(self):
        with patch.object(project_tasks, "python") as python, patch.object(project_tasks, "run") as run:
            with self.assertRaisesRegex(invoke.Exit, "--installer pip or --installer uv"):
                project_tasks.setup.body(invoke.Context(), installer="unsupported")
            python.assert_not_called()
            run.assert_not_called()


if __name__ == "__main__":
    unittest.main()
