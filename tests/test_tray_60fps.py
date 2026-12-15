from danceflow_vibeflow.tray_icon import FPS, FRAME_COUNT, NANO, SIZES, load_frames, frame_index, next_delay_ms


def test_exact_clock():
    assert FPS == 60
    assert FRAME_COUNT == 90
    assert FRAME_COUNT * NANO // FPS == 1_500_000_000
    for index in range(FRAME_COUNT * 3):
        t = (index * NANO + FPS - 1) // FPS
        assert frame_index(t) == index % FRAME_COUNT
        assert 16 <= next_delay_ms(t) <= 17
    assert frame_index(NANO) == 60


def test_native_assets():
    for size in SIZES:
        frames = list(load_frames(size))
        assert len(frames) == FRAME_COUNT
        assert all(f.size == (size, size) for f in frames)
        assert all(f.getchannel("A").getextrema() == (255, 255) for f in frames)
        assert len({f.tobytes() for f in frames}) > 50
