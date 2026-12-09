"""Self-test for qa/color_frame.py on small fixture pages.
Usage: python qa/test_color_frame.py"""
import functools, http.server, os, sys, threading
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import color_frame as cf

def serve():
    h = functools.partial(http.server.SimpleHTTPRequestHandler, directory=os.path.join(HERE, "fixtures"))
    h.log_message = lambda *a: None
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), h)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, srv.server_address[1]

def main():
    srv, port = serve()
    base = f"http://127.0.0.1:{port}"
    a, b = cf.run_urls([f"{base}/contrast.html", f"{base}/keylow.html"], wait_ms=300)
    bad = []
    texts = {t["text"]: t for t in a["contrast"]["examples"]}
    if "Low contrast body text." not in texts:
        bad.append("missed low-contrast body text")
    if "Good body text on a panel." in texts:
        bad.append("flagged good body text")
    for hidden in ("Clipped invisible text", "Closed details text"):
        if hidden in texts:
            bad.append(f"counted hidden text: {hidden}")
    # large (26px) and bold 19px text at ~3.9:1 pass the 3:1 large-text threshold
    for ok in ("Large low-contrast text", "Bold low-contrast text"):
        if ok in texts:
            bad.append(f"large/bold text judged with the 4.5:1 body threshold: {ok}")
    if a["greyscale"]["status"] != "pass":
        bad.append(f"greyscale key item should pass, got {a['greyscale']}")
    if b["greyscale"]["status"] != "fail":
        bad.append(f"greyscale key item should fail, got {b['greyscale']}")
    if a["exit"] or b["exit"]:
        bad.append("warning-only mode must exit 0")
    s = cf.run_urls([f"{base}/contrast.html"], strict=True, wait_ms=300)[0]
    if not s["exit"]:
        bad.append("--strict must exit 1 on findings")
    srv.shutdown()
    for x in bad:
        print("FAIL:", x)
    print("PASS" if not bad else f"{len(bad)} problem(s)")
    sys.exit(1 if bad else 0)

if __name__ == "__main__":
    main()
