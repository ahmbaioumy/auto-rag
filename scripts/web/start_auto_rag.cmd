@(if exist "C:\Users\lenovo\Desktop\Auto_RAG\autorag_staging\python\python.exe" ("C:\Users\lenovo\Desktop\Auto_RAG\autorag_staging\python\python.exe" -B -x "%~f0" %*) else (echo Auto-RAG cannot start: its Python folder autorag_staging\python is missing. & pause)) & exit /b
# The line below names the version that is started. Its packages, data and dummy databases lie beside it (-packages, -data, -databases).
APP = r"C:\Users\lenovo\Desktop\Auto_RAG\.worktrees\show-app"

import json, msvcrt, os, socket, subprocess, sys, time, urllib.error, urllib.request, webbrowser
from pathlib import Path

import psutil

DATA, BASES = Path(APP + "-data"), Path(APP + "-databases")
STATE, LOG = DATA / "process.json", DATA / "app.log"
START_LIMIT, STOP_LIMIT = 240, 15  # seconds (an open browser can keep the app from closing by itself)
# the prepared figures of each dummy database (no page in the app for them yet); any other database: none
PACKS = {"shop.sqlite": "shop_pack", "depot.sqlite": "depot_pack"}
ONLY_OURS = ("Show version: connect only shop.sqlite or depot.sqlite. "
             "With any other database this version can show wrong numbers.")


def fail(sentence):
    print("\n" + sentence)
    if not os.environ.get("AUTORAG_QUIET"):
        input("Press Enter to close this window.")
    sys.exit(1)


def running():
    """The process this file started earlier, only if it is still the very same one."""
    try:
        kept = json.loads(STATE.read_text(encoding="utf-8"))
        proc = psutil.Process(kept["pid"])
        if abs(proc.create_time() - kept["created"]) < 1:
            return proc
    except (OSError, ValueError, KeyError, psutil.Error):
        pass
    return None


def stop():
    proc = running()
    if proc is None:
        print("Auto-RAG is not running.")
    else:
        family = [proc, *proc.children(recursive=True)]
        # "close the window" signal, sent from a helper that joins the app's hidden console
        helper = ("import ctypes,sys; k=ctypes.windll.kernel32; p=int(sys.argv[1]); k.FreeConsole(); "
                  "k.AttachConsole(p) and k.GenerateConsoleCtrlEvent(1, p)")
        subprocess.run([sys.executable, "-I", "-c", helper, str(proc.pid)], timeout=STOP_LIMIT)
        _, alive = psutil.wait_procs(family, timeout=STOP_LIMIT)
        for one in alive:
            one.kill()
        if psutil.wait_procs(alive, timeout=STOP_LIMIT)[1]:
            fail("Auto-RAG could not be stopped. Please restart the computer.")
        print("Auto-RAG is stopped.")
    STATE.unlink(missing_ok=True)
    if not os.environ.get("AUTORAG_QUIET"):
        time.sleep(3)


def page_answers(url):
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        opener.open(url + "/login", timeout=2)
    except urllib.error.HTTPError:
        pass
    except OSError:
        return False
    return True


def use_figures(settings, cfg):
    """Before a start: the prepared figures that belong to the connected database; none for any other one."""
    import yaml

    ours = {os.path.normcase(str(BASES / name)): pack for name, pack in PACKS.items()}
    found = [ours.get(os.path.normcase(os.path.abspath(str(e.get("database", "")))), "")
             for e in cfg.get("sources.sql_connections") or []]
    pack = PACKS["shop.sqlite"] if not found else "" if "" in found else found[0]
    if pack != str(cfg.get("knowledge.active_domain_pack") or ""):
        raw = yaml.safe_load(settings.read_text(encoding="utf-8"))
        raw.setdefault("knowledge", {}).update(domain_packs_folder=str(BASES / "packs"), active_domain_pack=pack)
        settings.write_text(yaml.safe_dump(raw, sort_keys=False, allow_unicode=True), encoding="utf-8")
    return bool(pack)


def start():
    print("Auto-RAG: one moment ...", flush=True)
    if not Path(APP, "autorag", "app_main.py").is_file():
        fail("Auto-RAG cannot start: the program folder is missing: " + APP)
    os.environ.update(LOCALAPPDATA=str(DATA), PYTHONPATH=APP + os.pathsep + APP + "-packages", PYTHONUNBUFFERED="1")
    os.chdir(APP)
    sys.path[:0] = [APP, APP + "-packages"]
    import yaml
    from autorag import app_main
    from autorag.engine.config import ConfigService

    settings = app_main.settings_path(None, ConfigService())
    if not settings.exists():  # first start: only the measure file has no page in the app yet
        settings.parent.mkdir(parents=True, exist_ok=True)
        settings.write_text(yaml.safe_dump({"knowledge": {"domain_packs_folder": str(BASES / "packs"),
                                                          "active_domain_pack": PACKS["shop.sqlite"]}}), encoding="utf-8")
    try:
        cfg = ConfigService(user_config_path=settings).load()
    except Exception as exc:
        fail("Auto-RAG cannot start: the settings file has a mistake: {} ({})".format(settings, type(exc).__name__))
    port = int(cfg.get("network.engine_port"))
    url = "http://127.0.0.1:{}".format(port)

    foreign = False
    with (DATA / "start.lock").open("a") as lock:  # one start at a time: a quick second double click waits here
        while True:
            try:
                lock.seek(0)
                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
                break
            except OSError:
                time.sleep(0.3)
        proc = running()
        if proc is None:
            foreign = not use_figures(settings, cfg)
            if foreign:
                print(ONLY_OURS)
            with socket.socket() as probe:
                probe.settimeout(2)
                if probe.connect_ex(("127.0.0.1", port)) == 0:
                    fail("Auto-RAG cannot start: another program (or a second copy) already uses " + url)
            hidden = subprocess.STARTUPINFO()
            hidden.dwFlags, hidden.wShowWindow = subprocess.STARTF_USESHOWWINDOW, 0
            with LOG.open("ab") as log:
                began = subprocess.Popen([sys.executable, "-B", "-m", "autorag.app_main"], cwd=APP, stdin=subprocess.DEVNULL,
                                         stdout=log, stderr=subprocess.STDOUT, startupinfo=hidden,
                                         creationflags=subprocess.CREATE_NEW_CONSOLE | subprocess.CREATE_NEW_PROCESS_GROUP)
            proc = psutil.Process(began.pid)
            STATE.write_text(json.dumps({"pid": proc.pid, "created": proc.create_time()}), encoding="utf-8")
            print("Starting Auto-RAG, please wait ...")
        else:
            print("Auto-RAG is already running.")

    since = time.monotonic()
    while not page_answers(url):
        if not proc.is_running():
            STATE.unlink(missing_ok=True)
            fail("Auto-RAG could not start. The reason is at the end of this file: " + str(LOG))
        if time.monotonic() - since > START_LIMIT:
            stop()
            fail("Auto-RAG did not answer in time and was stopped. See: " + str(LOG))
        time.sleep(0.3)
    print("Ready after {:.0f} seconds: {}".format(time.monotonic() - since, url))
    print("Instructions: " + str(BASES / "Try it.html"))
    token = app_main.app_root(ConfigService()) / str(ConfigService().engine_setting("app_main", "first_admin_token_file"))
    if not os.environ.get("AUTORAG_QUIET"):
        if token.exists():  # first start only: the page asks for the setup code in this file
            subprocess.Popen(["notepad.exe", str(token)], creationflags=subprocess.DETACHED_PROCESS)
        if not webbrowser.open(url + "/"):
            fail("Auto-RAG is running. Open this address in your browser: " + url)
        if foreign:
            input("Press Enter to close this window.")
        time.sleep(3)


stop() if sys.argv[1:] == ["stop"] else start()
