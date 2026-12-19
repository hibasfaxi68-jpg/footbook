from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_homepage_starts_with_scroll_goal_story():
    page = (ROOT / "templates" / "index.html").read_text(encoding="utf-8")
    assert page.index('id="goal-story"') < page.index('class="trust-strip"')
    assert 'id="goal-film"' in page
    assert 'id="goal-finish"' in page
    assert 'video/goal-film.mp4' in page
    assert 'video/goal-poster.jpg' in page


def test_goal_story_controller_is_loaded_and_present():
    page = (ROOT / "templates" / "index.html").read_text(encoding="utf-8")
    controller = ROOT / "static" / "goal-story.js"
    assert controller.is_file()
    assert "goal-story.js" in page
    code = controller.read_text(encoding="utf-8")
    assert "currentTime" in code
    assert "GLTFLoader" not in code
    assert "WebGLRenderer" not in code
    assert "cdn.mint.gg/owned-artifacts" not in code
    assert "requestAnimationFrame" in code


def test_goal_story_respects_reduced_motion_and_language():
    controller = (ROOT / "static" / "goal-story.js").read_text(encoding="utf-8")
    assert "prefers-reduced-motion" in controller
    assert "footbook:languagechange" in controller


def test_service_worker_precaches_goal_story_controller():
    worker = (ROOT / "static" / "sw.js").read_text(encoding="utf-8")
    assert "footbook-shell-v" in worker
    assert "/static/goal-story.js" in worker
    assert "/static/video/" in worker
