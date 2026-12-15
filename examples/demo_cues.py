"""Run with the VibeFlow tray open; synthetic, no models or media."""
from danceflow_vibeflow.cues import publish_cue, flush_cues

if __name__ == "__main__":
    publish_cue(producer="PixelCue", kind="tags", subject="synthetic.png",
                evidence="interpretation", summary="2 synthetic tags", details={"tags": ["blue", "square"]})
    flush_cues(12)
