import time

from jagjag.pages.map import age_alpha, build_items
from jagjag.pages.record import RecordSession, fmt_clock
from jagjag.pages.time import validate_schedule
from jagjag.services.heading import HeadingFilter
from jagjag.services.history_manager import HistoryManager
from jagjag.services.tracker import Pipeline
from jagjag.util.math_body_health import BodyMath
from jagjag.util.math_location import distance_m, path_length


def test_bmi_dan_kategori():
    assert BodyMath.GetBMI(70, 175) == 22.86
    assert BodyMath.GetBodyCategory(22.86, 30) == "MBG Tercapai"
    assert BodyMath.GetBodyCategory(16, 30) == "Sangat perlu MBG"
    assert BodyMath.GetBodyCategory(22, 10) == "Memerlukan penilaian anak"


def test_jarak():
    assert 100 < distance_m(-6.9175, 107.6191, -6.9175, 107.6201) < 120
    assert path_length([[(0, 0), (0, 0.001)]]) > 100


def test_validasi_jadwal():
    assert validate_schedule("A", "2", "7:0, 18:30")[1] == ("A", ["07:00", "18:30"])
    assert validate_schedule("", "2", "07:00, 18:00")[0]
    assert validate_schedule("A", "2", "07:00, 07:00")[0]
    assert validate_schedule("A", "9", "07:00")[0]
    assert validate_schedule("A", "1", "25:00")[0]


def test_pipeline_filter_dan_segmen():
    got = []
    p = Pipeline(on_data=got.append, persist=False)
    t = time.time()
    assert not p.feed(0, 0, 500, t)                 # akurasi buruk ditolak
    assert not p.feed(-6.9, 107.6, 10, t - 60)      # fix usang ditolak
    assert p.feed(-6.9175, 107.6191, 8, t)          # fix pertama -> segmen baru
    assert p.feed(-6.9174, 107.6192, 8, t + 3)      # bergerak ~15 m -> tersimpan
    pts = [d for d in got if "lat" in d]
    assert len(pts) == 2 and pts[0]["seg"] == pts[1]["seg"]


def test_sesi_record():
    s = RecordSession()
    assert s.add_point(1, 1, 5) is True
    assert s.add_point(1, 2, 5) is False
    assert s.add_point(2, 2, 9) is True and len(s.segments) == 2
    s.handle_event("pause", 10)
    s.handle_event("resume", 20)
    assert s.paused_total == 10
    assert fmt_clock(3725) == "01:02:05"


def test_heading():
    h = HeadingFilter()
    h.update(90, 0.2)                                # terlalu lambat -> diabaikan
    assert h.value() is None
    h.update(359, 2); h.update(1, 2)
    assert min(h.value(), 360 - h.value()) < 5       # tidak loncat lewat 359 -> 0
    assert HeadingFilter.label(90) == "Timur"


def test_riwayat_dan_peta():
    items = build_items(HistoryManager.load())
    assert items and items[0]["alpha"] <= 1
    assert age_alpha(0) == 1.0 and age_alpha(100) == 0.12
