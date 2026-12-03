import asyncio
import math
import time

import flet as ft
import flet_geolocator as fg
import flet_map as fm

from jagjag.components.ui import BG, ERROR, MUTED, ORANGE, SURFACE, button, txt
from jagjag.pages.map import DEFAULT_CENTER, make_tile_layer
from jagjag.services.heading import HeadingFilter
from jagjag.services.history_manager import HistoryManager
from jagjag.services.tracker import Pipeline, simulate_walk

CHUNK = 150                    # titik per potongan polyline (hanya potongan terakhir yang berubah)
STOP_CONFIRM_SECONDS = 3
WATCHDOG_STALE = 30.0
WATCHDOG_FIRST_FIX = 90.0
GPS_INTERVAL_MS = 1500


def fmt_clock(seconds, paused=False):
    h, rem = divmod(int(max(0, seconds)), 3600)
    m, s = divmod(rem, 60)
    return f"{h:02d}:{m:02d}:{s:02d}" + ("  (jeda otomatis)" if paused else "")


class RecordSession:
    """State rekaman murni (tanpa UI) supaya mudah diuji."""

    def __init__(self):
        self.reset()

    def reset(self):
        self.recording = False
        self.started_at = 0.0
        self.paused = False
        self.pause_start = 0.0
        self.paused_total = 0.0
        self.segments = [[]]
        self.cur_sid = None
        self.marker_pos = None

    def add_point(self, lat, lon, sid):
        """Return True kalau titik ini memulai segmen baru."""
        new_segment = sid != self.cur_sid
        if new_segment:
            self.cur_sid = sid
            if self.segments[-1]:
                self.segments.append([])
        self.segments[-1].append((lat, lon))
        self.marker_pos = (lat, lon)
        return new_segment

    def handle_event(self, ev, ts):
        if ev == "pause" and not self.paused:
            self.paused = True
            self.pause_start = ts
        elif ev == "resume" and self.paused:
            self.paused_total += max(0, ts - self.pause_start)
            self.paused = False

    def paused_seconds(self, now):
        return self.paused_total + (max(0, now - self.pause_start) if self.paused else 0)

    def active_seconds(self, now):
        return max(0, now - self.started_at - self.paused_seconds(now))


class RecordPage:
    def __init__(self, ctx):
        self.ctx = ctx
        self.session = RecordSession()
        self.pipeline = None
        self.geo = None
        self.heading = HeadingFilter()

        self.follow_heading = False
        self.stop_armed = False
        self.centered = False
        self.foreground = True
        self.visible = False
        self._dialog_open = False
        self._tasks = []
        self._stop_task = None
        self._ticker_task = None
        self._last_raw = 0.0
        self._started_mono = 0.0
        self.gps_status = ""

        # ---- peta ----
        self._chunks = []       # list[list[(lat, lon)]]
        self._polys = []        # PolylineMarker per potongan (>= 2 titik)
        self.poly_layer = fm.PolylineLayer(polylines=[])
        self.human_icon = ft.Container(
            content=ft.Image(src="icon/track.png", width=32, height=32))
        self.human = fm.Marker(
            coordinates=fm.MapLatitudeLongitude(*DEFAULT_CENTER),
            width=32, height=32, content=self.human_icon, visible=False)
        self.marker_layer = fm.MarkerLayer(markers=[self.human])
        self.map = fm.Map(
            expand=True, initial_center=fm.MapLatitudeLongitude(*DEFAULT_CENTER),
            initial_zoom=14, min_zoom=10, max_zoom=17,
            layers=[make_tile_layer(), self.poly_layer, self.marker_layer])

        # ---- overlay ----
        self.timer = txt("00:00:00", size=22, weight=ft.FontWeight.W_500, max_lines=1)
        self.status = txt("Menunggu GPS...", size=12, color=MUTED)
        status_card = ft.Container(
            left=12, top=16, right=144, bgcolor=SURFACE, border_radius=16,
            padding=ft.Padding.symmetric(horizontal=12, vertical=8),
            content=ft.Column([self.timer, self.status], spacing=2, tight=True))

        self.compass_icon = ft.Icon(ft.Icons.NAVIGATION, size=34, color="#CA1111",
                                    rotate=ft.Rotate(angle=0))
        compass = ft.Container(
            width=56, height=56, border_radius=28,
            bgcolor=ft.Colors.with_opacity(0.9, "#FFFFFF"),
            alignment=ft.Alignment.CENTER, content=self.compass_icon)
        self.follow_btn = button("North-up", self._on_toggle_follow, bgcolor="#9E9E9E")
        self.follow_btn.width = 120
        right_col = ft.Column([compass, self.follow_btn], right=12, top=16,
                              horizontal_alignment=ft.CrossAxisAlignment.END, spacing=12)

        self.stop_btn = button("STOP", self._on_stop_pressed, bgcolor="#CA1111")
        self.stop_btn.width = 240
        self.stop_row = ft.Row([self.stop_btn], left=0, right=0, bottom=40,
                               alignment=ft.MainAxisAlignment.CENTER, visible=False)

        self.view = ft.Container(
            bgcolor=BG, expand=True,
            content=ft.Stack([self.map, status_card, right_col, self.stop_row], expand=True))

    # =====================================================================
    # Siklus halaman
    # =====================================================================

    async def on_enter(self):
        self.visible = True
        if self.session.recording:
            self._redraw_all()
            self._ensure_ticker()
        else:
            self._open_start_dialog()

    async def on_leave(self):
        self.visible = False

    def suspend_ui(self):
        self.foreground = False

    def resume_ui(self):
        self.foreground = True
        if self.session.recording and self.visible:
            self._redraw_all()
            self._tick()

    @property
    def ui_active(self):
        return self.foreground and self.visible

    # =====================================================================
    # Dialog mulai
    # =====================================================================

    def _open_start_dialog(self):
        if self._dialog_open:
            return
        self._dialog_open = True
        page = self.ctx.page
        started = {"ok": False}

        message = txt("", size=12, color=ERROR, visible=False)

        def warn(text):
            message.value = text
            message.visible = True
            message.update()

        async def back(e):
            page.pop_dialog()

        async def start(e):
            if started["ok"]:
                return
            message.visible = False
            message.update()
            ok, err = await self._preflight()
            if not ok:
                return warn(err)
            if not await self._begin():
                return warn("Gagal menjalankan perekaman.")
            started["ok"] = True
            page.pop_dialog()

        def dismissed(e):
            self._dialog_open = False
            if not started["ok"]:
                self.ctx.page.run_task(self.ctx.navigate, "Home")

        page.show_dialog(ft.AlertDialog(
            modal=True, bgcolor=SURFACE, on_dismiss=dismissed,
            title=ft.Text("Record"),
            content=ft.Column([txt("Siap mulai merekam aktivitasmu?", color=MUTED), message],
                              tight=True, spacing=12, width=280),
            actions=[button("Back", back, bgcolor="#9E9E9E"),
                     button("Start", start, bgcolor=ORANGE)],
        ))

    async def _preflight(self):
        """Cek izin & GPS. Return (ok, pesan_error)."""
        if not self.ctx.is_mobile:
            return True, ""
        geo = self.ctx.geolocator
        try:
            status = await geo.get_permission_status()
            if status in (fg.GeolocatorPermissionStatus.DENIED,
                          fg.GeolocatorPermissionStatus.UNABLE_TO_DETERMINE):
                status = await geo.request_permission()
            if status == fg.GeolocatorPermissionStatus.DENIED_FOREVER:
                return False, "Izin lokasi ditolak permanen. Aktifkan lewat Pengaturan aplikasi."
            if status in (fg.GeolocatorPermissionStatus.DENIED,
                          fg.GeolocatorPermissionStatus.UNABLE_TO_DETERMINE):
                return False, "Izin lokasi diperlukan untuk merekam."
            if not await geo.is_location_service_enabled():
                return False, "GPS mati. Nyalakan lokasi dulu, lalu tekan Start lagi."
        except Exception as e:
            print("[record] cek izin/GPS error:", repr(e))
            return False, "Gagal memeriksa izin atau GPS."

        try:  # izin notifikasi (Android 13+) agar notifikasi foreground service tampil
            await self.ctx.notifications.request_permissions()
        except Exception:
            pass
        return True, ""

    # =====================================================================
    # Mulai / berhenti
    # =====================================================================

    async def _begin(self):
        s = self.session
        s.reset()
        s.recording = True
        s.started_at = time.time()
        self._started_mono = time.monotonic()
        self._last_raw = 0.0
        self.gps_status = ""
        self.centered = False
        self.heading.reset()
        self._chunks, self._polys = [], []
        self.poly_layer.polylines = []
        self.human.visible = False
        self.timer.value = "00:00:00"
        self.status.value = "Menunggu GPS..."
        self.stop_row.visible = True

        self.pipeline = Pipeline(on_data=self._on_pipeline_data)

        try:
            if self.ctx.is_mobile:
                self._start_stream()
            else:
                self._spawn(simulate_walk, self.pipeline, lambda: self.session.recording)
        except Exception as e:
            print("[record] start stream error:", repr(e))
            s.recording = False
            self.stop_row.visible = False
            return False

        self._ensure_ticker()
        self._spawn(self._watchdog)
        self.view.update()
        return True

    def _spawn(self, handler, *args):
        """Jalankan coroutine function sebagai task di event loop halaman."""
        task = self.ctx.page.run_task(handler, *args)
        self._tasks.append(task)
        return task

    def _ensure_ticker(self):
        if self._ticker_task is None or self._ticker_task.done():
            self._ticker_task = self._spawn(self._ticker)

    # ---------------- stream GPS ----------------

    def _geo_config(self):
        if self.ctx.page.platform == ft.PagePlatform.ANDROID:
            return fg.GeolocatorAndroidConfiguration(
                accuracy=fg.GeolocatorPositionAccuracy.BEST,
                distance_filter=0,
                interval_duration=ft.Duration(milliseconds=GPS_INTERVAL_MS),
                foreground_notification_config=fg.ForegroundNotificationConfiguration(
                    notification_title="JAGJAG sedang merekam",
                    notification_text="Rute aktivitasmu sedang direkam.",
                    notification_channel_name="Perekaman rute",
                    notification_enable_wake_lock=True,
                    notification_set_ongoing=True,
                ),
            )
        return fg.GeolocatorConfiguration(
            accuracy=fg.GeolocatorPositionAccuracy.BEST, distance_filter=0)

    def _start_stream(self):
        self._stop_stream()
        self.geo = fg.Geolocator(
            configuration=self._geo_config(),
            on_position_change=self._on_position,
            on_error=self._on_geo_error,
        )
        self.ctx.page.services.append(self.geo)
        self.ctx.page.update()

    def _stop_stream(self):
        if self.geo is not None:
            try:
                self.ctx.page.services.remove(self.geo)
                self.ctx.page.update()
            except Exception as e:
                print("[record] stop stream error:", repr(e))
            self.geo = None

    def _on_geo_error(self, e):
        self.gps_status = f"GPS error: {str(e.data)[:60]}"

    def _on_position(self, e):
        s = self.session
        pos = e.position
        if not s.recording or pos is None:
            return
        self._last_raw = time.time()

        ts = pos.timestamp.timestamp() if pos.timestamp else time.time()
        acc = pos.accuracy or 0.0
        self.heading.update(pos.heading, pos.speed)

        ok = self.pipeline.feed(pos.latitude, pos.longitude, acc, ts)
        if ok:
            self.gps_status = f"GPS aktif (±{acc:.0f} m)"
        else:
            self.gps_status = f"Sinyal lemah (±{acc:.0f} m), coba di tempat terbuka"

    # ---------------- data dari pipeline ----------------

    def _on_pipeline_data(self, data):
        s = self.session
        if "ev" in data:
            s.handle_event(data["ev"], float(data.get("ts", time.time())))
            return
        try:
            lat, lon = float(data["lat"]), float(data["lon"])
            ts = float(data.get("ts", 0))
        except (KeyError, ValueError, TypeError):
            return
        if ts < s.started_at - 1:
            return
        new_segment = s.add_point(lat, lon, data.get("seg", 0))
        if self.ui_active:
            self._draw_point(lat, lon, new_segment)
            self._after_point(lat, lon)

    # =====================================================================
    # Gambar jalur
    # =====================================================================

    def _poly(self, pts):
        return fm.PolylineMarker(
            coordinates=[fm.MapLatitudeLongitude(la, lo) for la, lo in pts],
            color=ORANGE, stroke_width=3,
            stroke_cap=ft.StrokeCap.ROUND, stroke_join=ft.StrokeJoin.ROUND)

    def _draw_point(self, lat, lon, new_segment):
        p = (lat, lon)
        if new_segment or not self._chunks:
            self._chunks.append([p])
            self._polys.append(None)
        else:
            cur = self._chunks[-1]
            cur.append(p)
            idx = len(self._chunks) - 1
            if self._polys[idx] is None:
                self._polys[idx] = self._poly(cur)
                self.poly_layer.polylines = [x for x in self._polys if x]
            else:
                self._polys[idx].coordinates = [
                    fm.MapLatitudeLongitude(la, lo) for la, lo in cur]
            if len(cur) >= CHUNK:
                self._chunks.append([p])
                self._polys.append(None)
        self.poly_layer.update()

    def _redraw_all(self):
        self._chunks, self._polys = [], []
        for seg in self.session.segments:
            cur = []
            for p in seg:
                cur.append(p)
                if len(cur) >= CHUNK:
                    self._chunks.append(cur)
                    cur = [p]
            if cur:
                self._chunks.append(cur)
        self._polys = [self._poly(c) if len(c) >= 2 else None for c in self._chunks]
        self.poly_layer.polylines = [x for x in self._polys if x]
        if self.session.marker_pos:
            self._move_marker(*self.session.marker_pos)
        self.view.update()

    def _move_marker(self, lat, lon):
        self.human.coordinates = fm.MapLatitudeLongitude(lat, lon)
        self.human.visible = True
        self._apply_heading_visuals(update=False)
        self.marker_layer.update()

    def _after_point(self, lat, lon):
        self._move_marker(lat, lon)
        if not self.centered or self.follow_heading:
            self.centered = True
            self._spawn(self._center, lat, lon)

    async def _center(self, lat, lon):
        h = self.heading.value()
        rotation = -h if (self.follow_heading and h is not None) else None
        try:
            await self.map.move_to(
                destination=fm.MapLatitudeLongitude(lat, lon), rotation=rotation,
                animation_duration=ft.Duration(milliseconds=400))
        except Exception as e:
            print("[record] move_to gagal:", repr(e))

    # =====================================================================
    # Kompas / heading
    # =====================================================================

    def _apply_heading_visuals(self, update=True):
        h = self.heading.value()
        self.compass_icon.rotate = ft.Rotate(angle=-math.radians(h or 0))
        self.human.rotate = self.follow_heading
        self.human_icon.rotate = ft.Rotate(
            angle=0 if self.follow_heading else math.radians(h or 0))
        if update:
            self.compass_icon.update()
            self.human_icon.update()

    async def _on_toggle_follow(self, e):
        self.follow_heading = not self.follow_heading
        self.follow_btn.content = "Heading-up" if self.follow_heading else "North-up"
        self.follow_btn.bgcolor = ORANGE if self.follow_heading else "#9E9E9E"
        self.follow_btn.update()
        self._apply_heading_visuals()
        self.marker_layer.update()

        if self.follow_heading and self.session.marker_pos:
            await self._center(*self.session.marker_pos)
        else:
            try:
                await self.map.reset_rotation()
            except Exception:
                pass

    # =====================================================================
    # Timer & watchdog
    # =====================================================================

    async def _ticker(self):
        while self.session.recording:
            try:
                self._tick()
            except Exception as e:
                print("[record] tick error:", repr(e))
            await asyncio.sleep(1)

    def _tick(self):
        s = self.session
        if self.pipeline:
            self.pipeline.flush()
        if not self.ui_active:
            return

        self.timer.value = fmt_clock(s.active_seconds(time.time()), s.paused)

        if s.marker_pos:
            pos = f"{s.marker_pos[0]:.5f}, {s.marker_pos[1]:.5f}"
        else:
            pos = self.gps_status or "Menunggu GPS..."
        direction = HeadingFilter.label(self.heading.value())
        lines = [pos]
        if direction:
            lines.append(direction)
        if s.marker_pos and self.gps_status:
            lines.append(self.gps_status)
        self.status.value = "\n".join(lines)

        self._apply_heading_visuals(update=False)
        self.view.update()

    async def _watchdog(self):
        while self.session.recording:
            await asyncio.sleep(5)
            if not self.session.recording or not self.ctx.is_mobile:
                continue
            waited = time.monotonic() - self._started_mono
            if not self._last_raw:
                self.gps_status = f"Menunggu sinyal GPS ({int(waited)} dtk)..."
                stale = waited > WATCHDOG_FIRST_FIX
            else:
                stale = time.time() - self._last_raw > WATCHDOG_STALE
            if stale:
                self.gps_status = "Tidak ada sinyal, mendaftar ulang GPS..."
                try:
                    self._start_stream()
                except Exception as e:
                    print("[record] restart stream gagal:", repr(e))
                self._last_raw = time.time()
                self._started_mono = time.monotonic()

    # =====================================================================
    # STOP (tekan 2x dalam 3 detik)
    # =====================================================================

    async def _on_stop_pressed(self, e):
        if not self.session.recording:
            return
        if not self.stop_armed:
            self._set_armed(True)
            self._stop_task = self.ctx.page.run_task(self._disarm_later)
            return
        self._set_armed(False)
        await self.stop_tracking()

    async def _disarm_later(self):
        await asyncio.sleep(STOP_CONFIRM_SECONDS)
        self._set_armed(False)

    def _set_armed(self, armed):
        self.stop_armed = armed
        self.stop_btn.content = "Tekan lagi untuk berhenti" if armed else "STOP"
        self.stop_btn.bgcolor = "#7A0A0A" if armed else "#CA1111"
        try:
            self.stop_btn.update()
        except Exception:
            pass

    async def stop_tracking(self):
        s = self.session
        self._set_armed(False)
        self._stop_stream()

        if self.pipeline:
            self.pipeline.flush()

        now = time.time()
        s.recording = False
        saved = None
        try:
            saved = HistoryManager.add(
                started_at=s.started_at, ended_at=now,
                paused_s=s.paused_seconds(now), segments=s.segments)
        except Exception as e:
            print("[record] simpan riwayat error:", repr(e))

        for t in self._tasks:
            try:
                t.cancel()
            except Exception:
                pass
        self._tasks.clear()
        self._ticker_task = None

        if self.follow_heading:
            self.follow_heading = False
            self.follow_btn.content = "North-up"
            self.follow_btn.bgcolor = "#9E9E9E"
        self.stop_row.visible = False
        s.marker_pos = None
        s.paused = False
        self.human.visible = False

        self.ctx.snack("Perekaman disimpan ke riwayat" if saved
                       else "Perekaman dihentikan (jalur terlalu pendek, tidak disimpan)")
        await self.ctx.navigate("Home")
