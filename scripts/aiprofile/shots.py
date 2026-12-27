"""Pictures of the group "AI profile" for the person who checks it: the real page in a real browser, on an invented
database. The model service is a stand-in that only reports PC facts (no model is started).

    python scripts/aiprofile/shots.py OUTPUT_FOLDER
"""

from __future__ import annotations

import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

import uvicorn
from playwright.sync_api import sync_playwright

from autorag.engine.ai_path import stored_choice
from autorag.engine.config import ConfigService
from autorag.tests.test_admin_model_page import _ModelService
from autorag.tests.test_app8_admin_users import AdminWorld, _PASSWORD
from autorag.ui.server import create_app

PORT = 8000
URL = "http://127.0.0.1:{}".format(PORT)


def serve(world: AdminWorld, service, model):
    _gate, _entry, answers = world.app.parts()
    app = create_app(service, world.app.auth, world.app.auth.codec, answers, admin=world.knowledge,
                     model_service=model)
    app.state.bound_port = PORT
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=PORT, log_level="warning"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    while not server.started:
        time.sleep(0.2)

    def stop() -> None:
        server.should_exit = True
        thread.join()
    return stop


def main(out: Path) -> None:
    out.mkdir(parents=True, exist_ok=True)
    case = unittest.TestCase()
    world = AdminWorld(case)
    saved = Path(tempfile.mkdtemp()) / "settings.yaml"
    world.app.svc.user_config_path = saved
    gb, mb = 2 ** 30, 2 ** 20
    model = _ModelService()

    def pc(memory: int, processors: int, size: int, source: str = "local") -> None:
        model.extra = {"total_memory": memory * gb, "processors": processors,
                       "files": ({"name": "model.gguf", "size": size * mb, "fits": "yes"},),
                       "selected": {"source": source, "model_file": "model.gguf", "endpoint": "company server"}}

    pc(16, 8, 2500)
    stop = serve(world, world.app.svc, model)
    with sync_playwright() as pw:
        page = pw.chromium.launch().new_page(viewport={"width": 1280, "height": 900})
        def sign_in() -> None:
            page.goto(URL + "/login")
            page.fill("#username", "ada")
            page.fill("#password", _PASSWORD)
            page.click("button[type=submit]")
            page.wait_for_load_state()

        sign_in()

        def open_page() -> None:
            page.goto(URL + "/admin/model")

        def picture(name: str) -> None:
            page.locator("#ai-profile").screenshot(path=str(out / (name + ".png")))
            print(name, page.locator("#ai-profile > p").nth(2).inner_text().replace("\n", " | "))

        def save() -> None:
            with page.expect_navigation():
                page.locator("form[action='/admin/model/settings'] button").click()

        open_page()
        page.screenshot(path=str(out / "00-whole-page.png"), full_page=True)
        for number, (profile, facts) in enumerate((("weak", (16, 8, 2500)), ("middle", (16, 8, 4500)),
                                                   ("strong", (64, 32, 9000))), 1):
            pc(*facts)
            open_page()
            page.select_option("select[name=profile]", profile)
            save()
            picture("0{}-{}".format(number, profile))
        pc(16, 8, 2500, "company")
        open_page()
        picture("04-company-server")
        pc(16, 8, 2500)
        open_page()
        page.click("#ai-profile summary")
        picture("05-details")
        page.fill("input[name=turn_seconds]", "60")
        save()
        stop()
        restarted = ConfigService()
        restarted.user_config_path = saved
        world.app.svc.user_config_path = saved
        print("read after restart:", stored_choice(restarted, "turn_seconds"), stored_choice(restarted, "profile"))
        stop = serve(world, world.app.svc, model)
        sign_in()
        open_page()
        page.click("#ai-profile summary")
        picture("06-changed-value-after-restart")
        page.click("[data-profile-reset]")
        picture("07-back-to-recommended-before-save")
        save()
        page.click("#ai-profile summary")
        picture("08-recommended-saved")
        print("after back to recommended:", stored_choice(restarted, "turn_seconds"), stored_choice(restarted, "profile"))
        page.click("#ai-profile summary")
        page.fill("input[name=out_tokens]", "1")
        save()
        page.screenshot(path=str(out / "09-wrong-value-refused.png"), full_page=True)
        print("after the wrong value:", stored_choice(restarted, "out_tokens"))
    stop()
    case.doCleanups()


if __name__ == "__main__":
    main(Path(sys.argv[1]))
