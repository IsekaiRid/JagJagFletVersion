"""Uji asap UI: semua halaman dibuat & dijalankan dengan page palsu."""
import asyncio
from unittest.mock import MagicMock

import flet as ft
import pytest


@pytest.fixture(autouse=True)
def no_update(monkeypatch):
    monkeypatch.setattr(ft.BaseControl, "update", lambda self: None, raising=False)


def make_ctx():
    from jagjag.app import App

    page = MagicMock()
    page.platform = ft.PagePlatform.LINUX
    page.services = []
    tasks = []

    def run_task(handler, *a, **k):
        t = asyncio.get_running_loop().create_task(handler(*a, **k))
        tasks.append(t)
        return t

    page.run_task = run_task
    app = App(page)
    app._tasks = tasks
    return app


def test_semua_halaman_dan_rekaman():
    async def run():
        app = make_ctx()
        await app.navigate("Home")
        await app.navigate("Map")
        await app.navigate("Time")
        await app.navigate("Profile")
        assert app.pages["Profile"].nama.value == "R"
        assert app.pages["Profile"].imt.value != "-"

        # buka dialog-dialog
        app.pages["Profile"]._open_settings(None)
        app.pages["Profile"]._open_edit()
        app.pages["Profile"]._open_crash()
        app.pages["Time"]._open_add(None)
        app.pages["Home"].show_profile_dialog()

        # alur rekaman penuh (simulator desktop)
        await app.navigate("Record")
        rec = app.pages["Record"]
        assert await rec._begin()
        await asyncio.sleep(4.2)
        assert rec.session.marker_pos is not None
        assert rec._chunks
        await rec._on_toggle_follow(None)
        await rec._on_toggle_follow(None)
        rec.suspend_ui(); rec.resume_ui()
        await rec._on_stop_pressed(None)
        assert rec.stop_armed
        await rec._on_stop_pressed(None)
        assert not rec.session.recording
        for t in app._tasks:
            t.cancel()

    asyncio.run(run())
