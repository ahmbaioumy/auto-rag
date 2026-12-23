"""Starts one candidate (TRIAL_UI=vanna|chainlit) twice - open, then outside blocked - and drives it in a headless browser."""
import json, os, pathlib, secrets, subprocess, sys, time, urllib.request
HERE = pathlib.Path(__file__).resolve().parent
EV = HERE / "evidence"; EV.mkdir(exist_ok=True)
UI = os.environ["TRIAL_UI"]; PORT = {"vanna": 8765, "chainlit": 8766}[UI]; URL = f"http://127.0.0.1:{PORT}"
Q1, Q2 = "Show handled contacts by team", "What is the average wait?"
LOCAL = ("127.0.0.1", "localhost", "[::1]")

def start(phase):
    work = HERE / "work"; work.mkdir(exist_ok=True)
    for f in work.glob("*.sqlite"): f.unlink()
    (EV / f"{UI}-{phase}-egress.jsonl").unlink(missing_ok=True)
    env = dict(os.environ, PYTHONPATH=str(HERE / "guard"), TRIAL_BLOCK="1" if phase == "blocked" else "0", TRIAL_EGRESS_LOG=str(EV / f"{UI}-{phase}-egress.jsonl"),
               CHAINLIT_AUTH_SECRET=secrets.token_hex(24), PYTHONUNBUFFERED="1")
    (EV / f"{UI}-{phase}-egress.jsonl").touch()
    cmd = [sys.executable, str(HERE / "vanna_app.py")] if UI == "vanna" else [sys.executable, "-m", "chainlit", "run", str(HERE / "chainlit_app.py"), "--headless", "--host", "127.0.0.1", "--port", str(PORT)]
    log = open(EV / f"{UI}-{phase}-server.log", "w")
    p = subprocess.Popen(cmd, env=env, cwd=work, stdout=log, stderr=subprocess.STDOUT)
    for _ in range(180):
        if p.poll() is not None: raise SystemExit(f"{UI} server stopped at start (see {UI}-{phase}-server.log)")
        try: urllib.request.urlopen(URL + "/", timeout=2); return p
        except Exception: time.sleep(1)
    p.kill(); raise SystemExit(f"{UI} server did not answer in 180 s")

def drive_vanna(page, shot, ok):
    page.goto(URL + "/"); page.wait_for_load_state("load"); shot("01-login")
    page.select_option("#emailInput", "admin@example.com"); page.click("#loginButton")
    page.wait_for_selector("vanna-chat", state="visible", timeout=20000); shot("02-logged-in")
    ok("component <vanna-chat> is defined", page.evaluate("!!customElements.get('vanna-chat')"))
    def ask(q, expect):
        page.locator("vanna-chat textarea").fill(q); page.locator("vanna-chat .send-button").click()
        page.get_by_text(expect).first.wait_for(timeout=30000)
    ask(Q1, "North"); page.wait_for_timeout(1500); shot("03-first-answer")
    ok("question answered with tool result", True)
    ok("tool steps visible", page.locator("vanna-chat").inner_text().lower().count("handled_by_team") > 0 or page.get_by_text("handled_by_team").count() > 0)
    ask(Q2, "Average wait"); shot("04-follow-up"); ok("follow-up answered", True)
    page.reload(); page.wait_for_load_state("load"); page.wait_for_selector("vanna-chat", timeout=20000); page.wait_for_timeout(1500); shot("05-after-reload")
    ok("history still there after reload", page.get_by_text("North").count() > 0)

def drive_chainlit(page, shot, ok):
    page.goto(URL + "/"); page.wait_for_selector("input[name=email]", timeout=30000); shot("01-login")
    page.fill("input[name=email]", "reviewer"); page.fill("input[name=password]", "trial-pass"); page.click("button[type=submit]")
    page.wait_for_selector("#chat-input", timeout=30000); shot("02-logged-in")
    def ask(q, expect):
        page.locator("#chat-input").click(); page.keyboard.type(q); page.locator("#chat-submit").click()
        page.get_by_text(expect).first.wait_for(timeout=30000)
    ask(Q1, "Handled contacts (invented)"); page.wait_for_timeout(1500); shot("03-first-answer")
    ok("question answered with tool result", True)
    ok("tool steps visible", page.get_by_text("handled_by_team").count() > 0)
    ask(Q2, "Average wait (invented)"); shot("04-follow-up"); ok("follow-up answered", True)
    page.reload(); page.wait_for_load_state("load"); page.wait_for_timeout(4000); shot("05-after-reload")
    link = page.locator("a[href^='/thread/'], [id^='thread-']").or_(page.get_by_text("Show handled contacts by").first)
    ok("past conversation listed after reload", link.count() > 0)
    if page.get_by_text("Handled contacts (invented)").count() == 0:
        link.first.click(); page.wait_for_timeout(4000); shot("06-conversation-reopened")
    ok("history still there (answers and steps visible)", page.get_by_text("Handled contacts (invented)").count() > 0 and page.get_by_text("Average wait (invented)").count() > 0)

def run_phase(phase, results):
    from playwright.sync_api import sync_playwright
    proc = start(phase); outside = []
    try:
        with sync_playwright() as p:
            b = p.chromium.launch(channel="msedge", headless=True, args=(["--proxy-server=http://127.0.0.1:9", "--proxy-bypass-list=127.0.0.1;localhost"] if phase == "blocked" else []))
            page = b.new_page(viewport={"width": 1280, "height": 900})
            def seen(r):
                if r.url.startswith("http") and r.url.split("/")[2].split(":")[0] not in ("127.0.0.1", "localhost"): outside.append(r.url.split("?")[0])
            page.on("request", seen)
            shot = lambda n: page.screenshot(path=str(EV / f"{UI}-{phase}-{n}.png"))
            def ok(name, value):
                results.append((phase, name, "works" if value else "does not work")); print(phase, name, value, flush=True)
            try: (drive_vanna if UI == "vanna" else drive_chainlit)(page, shot, ok)
            except Exception as e:
                results.append((phase, "stopped at", f"does not work: {type(e).__name__}: {str(e)[:200]}")); print(phase, "ERROR", e, flush=True)
                try: shot("99-error")
                except Exception: pass
            b.close()
    finally:
        proc.terminate(); proc.wait(timeout=15)
    egress = [json.loads(l) for l in (EV / f"{UI}-{phase}-egress.jsonl").read_text().splitlines() if l]
    return sorted(set(outside)), egress

results = []; summary = {}
for phase in ("open", "blocked"):
    out, eg = run_phase(phase, results)
    summary[phase] = {"browser_outside_requests": out, "server_outside_connects": sorted({f"{e['host']}:{e['port']}" for e in eg})}
(EV / f"{UI}-results.json").write_text(json.dumps({"checks": results, "connections": summary}, indent=1))
print(json.dumps(summary, indent=1))
