"""Safe Shutdown: works while Studio owns the servo bus or robotd is unhealthy, and never cuts power mid-write."""
import asyncio
import contextlib
import importlib.machinery
import importlib.util
import io
import json
import os
import shutil
import subprocess
import sys
import types
import unittest
from pathlib import Path
from unittest import mock

from starlette.applications import Starlette
from starlette.routing import Route

from studio import maintenance
from tests.test_helper_bus import Base, H

HERE = Path(__file__).resolve().parent
DEPLOY = HERE.parent / "deploy"


def load(path, name):
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    mod = importlib.util.module_from_spec(importlib.util.spec_from_loader(name, loader))
    loader.exec_module(mod)
    return mod


@unittest.skipUnless(os.name == "posix", "root helper is Linux only")
class HelperGate(Base):
    ENV = {"MICRODUCK_MAINTENANCE_WORKER": "1"}

    def setUp(self):
        super().setUp()
        self.w.path("/run/microduck-updater").mkdir(parents=True)
        self.w.path("/run/microduck-updater/motion.lock").write_text("")
        self.w.path("/run/microduck-updater/motion.lock").chmod(0o600)

    def shutdown(self, verb="maintenance-shutdown"):
        real = os.fstat
        root_owned = lambda fd: types.SimpleNamespace(st_mode=real(fd).st_mode, st_uid=0)
        with mock.patch.object(H.os, "execve") as ex, mock.patch.object(H.os, "set_inheritable"), \
                mock.patch.object(H.os, "fstat", root_owned):
            ex.side_effect = SystemExit(0)
            try:
                self.call(verb, {}, env=self.ENV)
            except SystemExit:
                pass
        return ex.call_args.args[1][-1] if ex.called else None

    def test_shutdown_runs_while_studio_holds_bus(self):
        self.w.open_session()
        self.w.locks.add(H.SERVICE_LOCK)
        self.assertEqual(self.shutdown(), "shutdown")

    def test_shutdown_runs_when_robotd_owns_bus(self):
        self.assertEqual(self.shutdown(), "shutdown")

    def test_restore_is_still_refused_while_studio_holds_bus(self):
        self.w.open_session()
        self.w.locks.add(H.SERVICE_LOCK)
        self.assertIsNone(self.shutdown("maintenance-restore"))

    def test_lock_held_by_someone_else_is_refused(self):
        self.w.locks.add(H.SERVICE_LOCK)
        self.assertIsNone(self.shutdown())

    def test_handover_in_progress_is_refused(self):
        self.w.open_session()
        self.w.path(H.MARKER_DIR).mkdir(parents=True, exist_ok=True)
        self.w.path(H.MARKER).write_text("{}")
        self.assertIsNone(self.shutdown())


class MaintenanceShutdown(unittest.TestCase):
    def setUp(self):
        self.m = load(DEPLOY / "microduck-maintenance", "microduck_maintenance")
        self.calls = []
        self.m.systemctl = lambda *a: self.calls.append(a)
        self.m.studio_ready = mock.Mock(side_effect=ValueError("sessions open"))
        self.m.drain_studio = mock.Mock()
        self.m.unit_state = lambda u: "inactive"
        self.m.UPDATING = types.SimpleNamespace(exists=lambda: False)
        self.m.torque_unit_ready = lambda: True

    def go(self, held, relax=True, off=True):
        self.m.BUS_HELD = types.SimpleNamespace(exists=lambda: held)
        self.relax = mock.Mock(return_value=relax)
        self.m.relax_for_shutdown = self.relax
        self.m.off = lambda: off
        out = io.StringIO()
        with mock.patch.object(sys, "argv", ["x", "shutdown"]), contextlib.redirect_stdout(out):
            self.m.main()
        return json.loads(out.getvalue())

    def test_robotd_confirms(self):
        self.assertTrue(self.go(held=False)["torque_confirmed"])
        self.assertEqual(self.calls, [("--no-block", "poweroff")])

    def test_studio_holds_bus_skips_robotd(self):
        self.assertTrue(self.go(held=True, off=False)["scheduled"])
        self.relax.assert_not_called()
        self.assertEqual(self.calls, [("--no-block", "poweroff")])

    def test_unhealthy_robotd_still_powers_off(self):
        self.assertFalse(self.go(held=False, relax=False, off=False)["torque_confirmed"])
        self.assertEqual(self.calls, [("--no-block", "poweroff")])

    def test_open_studio_sessions_do_not_block_shutdown(self):
        m = load(DEPLOY / "microduck-maintenance", "microduck_maintenance")
        m.time = types.SimpleNamespace(monotonic=mock.Mock(side_effect=range(100)), sleep=lambda s: None)
        for reply in (mock.Mock(return_value=False), mock.Mock(side_effect=ConnectionRefusedError())):
            m.studio_reply = reply
            m.drain_studio(timeout=5)
            reply.assert_called_with("software-readiness")

    def test_refused_without_the_torque_service(self):
        self.m.torque_unit_ready = lambda: False
        with self.assertRaises(ValueError):
            self.go(held=True)
        self.assertEqual(self.calls, [])

    def test_gamepad_restart_cancels(self):
        states = iter(["inactive", "inactive", "active", "active"])
        self.m.unit_state = lambda u: next(states)
        with self.assertRaises(ValueError):
            self.go(held=True)
        self.assertEqual(self.calls, [])

    def test_relax_reports_dead_robotd(self):
        self.m.rpc = mock.Mock(side_effect=ConnectionRefusedError())
        self.assertFalse(self.m.relax_for_shutdown())


class HandlerShutdown(unittest.TestCase):
    def post(self, run, release, resume):
        auth = types.SimpleNamespace(has_password=lambda: True)
        handler = maintenance.make_handler(auth, lambda r: (None, {"csrf": "c"}), lambda r: True, None, release, resume)
        app = Starlette(routes=[Route("/m", handler, methods=["POST"])])
        sent = []

        async def go():
            body = json.dumps({"op": "shutdown", "confirmed": True}).encode()
            scope = {"type": "http", "method": "POST", "path": "/m", "raw_path": b"/m", "query_string": b"",
                     "headers": [(b"x-csrf", b"c")], "http_version": "1.1", "scheme": "http",
                     "server": ("d", 80), "client": ("c", 1), "root_path": ""}

            async def receive():
                return {"type": "http.request", "body": body, "more_body": False}

            async def send(m):
                sent.append(m)
            with mock.patch.object(maintenance, "run", run):
                await app(scope, receive, send)
        asyncio.run(go())
        return sent[0]["status"], json.loads(sent[1]["body"])

    def check(self, run, released=True):
        order = []

        async def release():
            order.append("release")
            return released

        async def resume():
            order.append("resume")

        def call(op, data=None):
            order.append(op)
            return run()
        return (*self.post(call, release, resume), order)

    def test_releases_before_shutdown(self):
        status, body, order = self.check(lambda: b'{"ok": true, "scheduled": true}')
        self.assertEqual((status, body["ok"], order), (200, True, ["release", "shutdown"]))

    def test_refusal_gives_bus_back(self):
        status, body, order = self.check(mock.Mock(side_effect=ValueError("busy")))
        self.assertEqual((status, body["error"], order), (400, "busy", ["release", "shutdown", "resume"]))

    def test_refusal_without_session_does_not_touch_robotd(self):
        self.assertEqual(self.check(mock.Mock(side_effect=ValueError("busy")), released=False)[2], ["release", "shutdown"])

    def test_lost_connection_leaves_bus_alone(self):
        self.assertEqual(self.check(mock.Mock(side_effect=ConnectionError()))[2], ["release", "shutdown"])


class HelperProbe(unittest.TestCase):
    """A slow boot must not disable the root helper until Studio restarts."""

    def setUp(self):
        from studio import helper
        self.h = helper
        self.addCleanup(setattr, helper, "_avail", helper._avail)
        self.addCleanup(setattr, helper, "_retry_at", None)
        helper._avail = helper._retry_at = None
        self.now = 100.0
        self.run = mock.Mock(side_effect=subprocess.TimeoutExpired("x", 5))
        for p in (mock.patch.object(helper.sys, "platform", "linux"),
                  mock.patch.object(helper.os.path, "exists", lambda p: True),
                  mock.patch.object(helper.subprocess, "run", self.run),
                  mock.patch.object(helper.time, "monotonic", lambda: self.now)):
            p.start()
            self.addCleanup(p.stop)

    def test_timeout_is_retried_later(self):
        self.assertFalse(self.h.available())
        self.assertFalse(self.h.available())
        self.assertEqual(self.run.call_count, 1)
        self.now += 31
        self.run.side_effect = None
        self.run.return_value = types.SimpleNamespace(returncode=2)
        self.assertTrue(self.h.available())
        self.assertTrue(self.h.available())
        self.assertEqual(self.run.call_count, 2)

    def test_user_action_waits_for_an_answer(self):
        self.assertFalse(self.h.available())
        self.run.side_effect = None
        self.run.return_value = types.SimpleNamespace(returncode=2)
        self.assertTrue(self.h.available_patient())
        self.assertEqual(self.run.call_args.kwargs["timeout"], 45)

    def test_missing_helper_is_still_remembered(self):
        self.run.side_effect = OSError()
        self.assertFalse(self.h.available_patient())
        self.assertFalse(self.h.available_patient())
        self.assertEqual(self.run.call_count, 1)


class PowerOffScripts(unittest.TestCase):
    def setUp(self):
        if sys.platform == "win32":
            self.skipTest("Linux only")
        self.pmic = load(DEPLOY / "shutdown" / "pmic_off.py", "pmic_off")
        self.regs = {0xED: 0x81, 0xEE: 0x7A, 0xF4: 0x18, 0xF9: 0, 0x0F: 0x0C}
        self.wrote, ptr = [], [0]

        def write(fd, b):
            ptr[0] = b[0]
            if len(b) > 1:
                self.regs[b[0]] = b[1]
                self.wrote.append((b[0], b[1]))
        self.pmic.os = types.SimpleNamespace(open=lambda *a: 9, O_RDWR=2, sync=lambda: None, write=write,
                                             read=lambda fd, n: bytes([self.regs[ptr[0]]]))
        self.pmic.fcntl = types.SimpleNamespace(ioctl=lambda *a: 0)
        self.pmic.time = types.SimpleNamespace(sleep=lambda s: None)
        self.pmic.open = lambda *a: io.StringIO("rk817\n")

    def test_poweroff_sets_only_dev_off(self):
        self.pmic.main("poweroff")
        self.assertEqual(self.wrote, [(0xF9, 0x60), (0x0F, 0x00), (0xF4, 0x19)])

    def test_reboot_never_writes(self):
        for mode in ("reboot", "kexec", ""):
            self.pmic.main(mode)
        self.assertEqual(self.wrote, [])

    def test_unknown_chip_never_writes(self):
        self.regs[0xED] = 0x80
        self.assertEqual(self.pmic.main("poweroff"), 1)
        self.assertEqual(self.wrote, [])

    def test_torque_packet_matches_studio_and_spares_bus_imu(self):
        from studio.bus import feetech
        t = load(DEPLOY / "shutdown" / "torque_off.py", "torque_off")
        params = bytes([40, 1]) + b"".join(bytes([i, 0]) for i in t.IDS)
        self.assertEqual(t.sync_off(t.IDS), feetech.FeetechBus._packet(feetech.BROADCAST, feetech.SYNC_WRITE, params))
        self.assertEqual(sorted(t.IDS), sorted(H.JOINT_IDS))

    def test_torque_script_ignores_a_running_system(self):
        t = load(DEPLOY / "shutdown" / "torque_off.py", "torque_off")
        t.subprocess = types.SimpleNamespace(run=lambda *a, **k: types.SimpleNamespace(stdout="running\n"))
        t.open_port = mock.Mock()
        with contextlib.redirect_stdout(io.StringIO()):
            t.main()
        t.open_port.assert_not_called()


@unittest.skipUnless(shutil.which("node"), "node not available")
class ButtonJs(unittest.TestCase):
    def test_wait_offline(self):
        url = (HERE.parent / "web" / "shutdown-button.js").as_uri()
        code = f"""
        const {{waitOffline}}=await import({json.dumps(url)});
        const sleep=async()=>{{}},mk=s=>{{let i=0;return async()=>{{if(s[Math.min(i++,s.length-1)]==='x')throw Error();}}}};
        console.log(JSON.stringify([await waitOffline({{probe:mk('..xxx'),sleep}}),
          await waitOffline({{probe:mk('.'),sleep}}),await waitOffline({{probe:mk('x.x.'),sleep}})]));"""
        r = subprocess.run(["node", "--input-type=module", "-e", code], capture_output=True, text=True, timeout=20)
        self.assertEqual(r.stdout.strip(), "[true,false,false]", r.stderr)


if __name__ == "__main__":
    unittest.main()
