"""Synthetic CUE progress: identity, archive, generic Qt card and tray entry."""
import os
import subprocess
import sys
import time

import pytest

from danceflow_vibeflow import cues
from danceflow_vibeflow.moves_receiver import History
from danceflow_vibeflow.progress import progress_key


def event(sequence, *, producer="Potbot", kind="potbot.model.residency.progress", update_id="a"*32,
          revision=0, state="running", value=None, maximum=None, instance="b"*32):
    record = {"pid":42, "instance_id":instance, "producer":producer}
    result = {"schema":1, **record, "sequence":sequence, "timestamp_ns":time.time_ns(),
              "kind":kind, "subject":"synthetic operation", "evidence":"metadata", "summary":"Synthetic progress",
              "details":{"progress":{"update_id":update_id,"revision":revision,"state":state,
                                     "value":value,"maximum":maximum}}}
    return record,result


@pytest.mark.parametrize("change", [
    {"update_id":"../not-an-id"}, {"revision":True}, {"revision":-1}, {"state":"approve"},
    {"state":[]}, {"value":5}, {"value":True,"maximum":100},
    {"value":101,"maximum":100}, {"value":0,"maximum":0},
])
def test_malformed_progress_rejected(change):
    rec, row = event(1)
    row["details"]["progress"].update(change)
    with pytest.raises(ValueError):
        cues.validated_cue(rec,row)


def test_durable_snapshot_correlates_and_never_regresses(tmp_path):
    history = History(tmp_path/"archive")
    history.put_cue(*event(1))
    cursor, rows = history.progress_snapshot()
    assert len(rows)==1 and rows[0]["details"]["progress"]["value"] is None
    # Unrelated notification type and second producer can use the same component.
    history.put_cue(*event(1, producer="RasterMoves", kind="image.render", value=2, maximum=10, instance="c"*32))
    history.put_cue(*event(2, revision=1, value=40, maximum=100))
    high, changed = history.progress_since(cursor)
    assert len(changed)==2 and {r["producer"] for r in changed}=={"Potbot","RasterMoves"}
    history.put_cue(*event(3, revision=2, state="uncertain"))
    history.put_cue(*event(4, revision=1, state="running", value=20, maximum=100))
    history.put_cue(*event(5, revision=3, state="completed"))
    history.put_cue(*event(5, revision=3, state="completed"))
    latest, changed = history.progress_since(high)
    assert len(changed)==1 and changed[0]["details"]["progress"]["state"]=="uncertain"
    # Every distinct observation is still retained for history.
    assert len(history.recent_cues())==6
    assert History(history.root).progress_snapshot()[0]==latest
    high, ordinary, count = history.cues_since(0, include_progress=False)
    assert not ordinary and count==0 and high==history.latest_cue_id()
    rec, row = event(6)
    row["details"]={"invocations":3}
    history.put_cue(rec,row)
    assert history.cues_since(high, include_progress=False)[2]==1


def _exercise_progress_qt_in_place_two_kinds(tmp_path):
    # QWidget requires QApplication, not a QCoreApplication left by another test.
    # This helper runs only in a fresh child interpreter.
    from PySide6.QtCore import QRect
    from PySide6.QtWidgets import QApplication
    from danceflow_vibeflow.progress_ui import ProgressNotifications
    app=QApplication([])
    history=History(tmp_path/"history")
    class Tray:
        def geometry(self):
            return QRect()
    panel=ProgressNotifications(Tray())
    try:
        history.put_cue(*event(1))
        history.put_cue(*event(1, producer="RasterMoves", kind="render", instance="c"*32, value=3, maximum=12))
        high, updates=history.progress_snapshot()
        for update in updates:
            panel.apply(update)
        card=panel.cards[progress_key(updates[0])]
        assert card.bar.maximum()==0
        other=panel.cards[progress_key(updates[1])]
        assert other.bar.maximum()==12 and other.bar.value()==3
        history.put_cue(*event(2, revision=1, value=65, maximum=100))
        high, updates=history.progress_since(high)
        panel.apply(updates[0])
        assert panel.cards[progress_key(updates[0])] is card
        assert card.bar.maximum()==100 and card.bar.value()==65
        history.put_cue(*event(3, revision=2, state="completed"))
        high, updates=history.progress_since(high)
        panel.apply(updates[0])
        assert card.bar.isHidden() and "Completed" in card.status.text()
        panel.open()
        app.processEvents()
        assert not panel.grab().isNull()
    finally:
        panel.close()


def test_progress_qt_in_place_two_kinds(tmp_path):
    pytest.importorskip("PySide6")
    import danceflow_vibeflow

    # Keep the entire real widget exercise, including its assertions, isolated
    # from process-global Qt application state (the approval tests may already
    # own a QCoreApplication). The child inherits the same source/installed-wheel
    # import configuration as the parent.
    code = (
        "import runpy,sys; from pathlib import Path; "
        "import danceflow_vibeflow; "
        "assert Path(danceflow_vibeflow.__file__).resolve() == Path(sys.argv[3]).resolve(); "
        "fixture=runpy.run_path(sys.argv[1]); "
        "fixture['_exercise_progress_qt_in_place_two_kinds'](Path(sys.argv[2]))"
    )
    completed = subprocess.run(
        [sys.executable, "-c", code, __file__, str(tmp_path), danceflow_vibeflow.__file__],
        env={**os.environ, "QT_QPA_PLATFORM": "offscreen"},
        capture_output=True, timeout=30,
    )
    assert completed.returncode == 0, completed.stderr.decode(errors="replace")


def test_tray_real_entrypoint_reads_correlated_progress(tmp_path):
    pytest.importorskip("PySide6")
    history=History(tmp_path/"history")
    history.put_cue(*event(1))
    history.put_cue(*event(2, revision=1, value=40, maximum=100))
    history.put_cue(*event(1, producer="RasterMoves", kind="image.render", instance="c"*32,
                          value=3, maximum=7))
    completed=subprocess.run(
        [sys.executable,"-m","danceflow_vibeflow.moves_tray","--smoke-test","--history-dir",str(history.root)],
        env={**os.environ,"QT_QPA_PLATFORM":"offscreen"}, capture_output=True, timeout=30,
    )
    assert completed.returncode==0, completed.stderr.decode(errors="replace")


def test_public_progress_helper_uses_existing_queue(monkeypatch):
    import queue
    class ExistingThread:
        def is_alive(self):
            return True
    monkeypatch.setattr(cues, "_queue", queue.Queue(maxsize=2))
    monkeypatch.setattr(cues, "_worker", ExistingThread())
    monkeypatch.delenv("VIBEFLOW_CUES", raising=False)
    progress = {"update_id":"a"*32, "revision":0, "state":"running", "value":4, "maximum":8}
    assert cues.publish_cue(producer="RasterMoves",kind="render",subject="fixture",
                            summary="Rendering", evidence="measurement",progress=progress)
    progress["value"]=7
    assert cues._queue.get_nowait()["details"]["progress"]["value"]==4
    with pytest.raises(ValueError):
        cues.publish_cue(producer="RasterMoves",kind="render",subject="fixture",
                         summary="Rendering", evidence="measurement",
                         progress=progress,details={"progress":progress})


def test_live_authenticated_progress_roundtrip(tmp_path):
    pytest.importorskip("socketio")
    pytest.importorskip("aiohttp")
    from pathlib import Path
    from danceflow_vibeflow import moves
    from danceflow_vibeflow.moves_receiver import Receiver
    from danceflow_vibeflow.temporary import TemporaryDirectory
    with TemporaryDirectory(prefix="vf-progress-",dir=Path("/tmp").resolve() if os.name!="nt" else None) as scratch:
        directory=Path(scratch)/"ipc"
        history=History(tmp_path/"history")
        svc=moves.MovesService(directory,producer="Potbot").start()
        receiver=Receiver(history,directory,interval=.05).start()
        try:
            assert svc.cue_interested.wait(8)
            def send(revision,state):
                svc.publish_cue({"producer":"Potbot","kind":"potbot.model.residency.progress",
                                 "subject":"fixture:small | GPU","summary":"Synthetic placement",
                                 "evidence":"metadata","details":{"progress":{"update_id":"a"*32,
                                 "revision":revision,"state":state,"value":None,"maximum":None}}})
            send(0,"running")
            send(1,"completed")
            snapshot=history.progress_snapshot()[1]
            assert len(snapshot)==1 and snapshot[0]["details"]["progress"]["state"]=="completed"
            assert len(history.recent_cues())==2
        finally:
            receiver.close()
            svc.close()
