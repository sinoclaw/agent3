from __future__ import annotations

from types import SimpleNamespace


def test_youtube_video_id_forms() -> None:
    from agent3.builtin_plugins.youtube import _video_id

    assert _video_id("dQw4w9WgXcQ") == "dQw4w9WgXcQ"
    assert _video_id("https://www.youtube.com/watch?v=dQw4w9WgXcQ") == "dQw4w9WgXcQ"
    assert _video_id("https://youtu.be/dQw4w9WgXcQ?t=10") == "dQw4w9WgXcQ"
    assert _video_id("https://www.youtube.com/shorts/dQw4w9WgXcQ") == "dQw4w9WgXcQ"
    assert _video_id("https://www.youtube.com/embed/dQw4w9WgXcQ") == "dQw4w9WgXcQ"


def test_youtube_transcript_formats_and_errors(monkeypatch) -> None:
    import youtube_transcript_api as yta

    from agent3.builtin_plugins.youtube import youtube_transcript

    calls: list[tuple[str, tuple[str, ...]]] = []

    class _FakeApi:
        def fetch(self, video_id, languages=("en",)):
            calls.append((video_id, tuple(languages)))
            return SimpleNamespace(
                snippets=[
                    SimpleNamespace(text="hello  world " * 60, start=0, duration=2),
                    SimpleNamespace(text="second line", start=65.4, duration=3),
                ]
            )

    monkeypatch.setattr(yta, "YouTubeTranscriptApi", _FakeApi)
    out = str(youtube_transcript.invoke({"url_or_id": "https://youtu.be/dQw4w9WgXcQ"}))
    assert "video_id: dQw4w9WgXcQ" in out
    assert "hello world" in out and "second line" in out
    assert calls == [("dQw4w9WgXcQ", ("zh-Hans", "zh-CN", "zh", "en"))]

    stamped = str(youtube_transcript.invoke({"url_or_id": "dQw4w9WgXcQ", "timestamps": True}))
    assert "[00:00] hello world" in stamped and "[01:05] second line" in stamped

    cut = str(youtube_transcript.invoke({"url_or_id": "dQw4w9WgXcQ", "max_chars": 500}))
    assert "truncated at 500 chars" in cut

    bad = str(youtube_transcript.invoke({"url_or_id": "not a video"}))
    assert bad.startswith("error:")
