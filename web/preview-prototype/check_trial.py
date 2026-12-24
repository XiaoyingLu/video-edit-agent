import sys
from playwright.sync_api import sync_playwright
eng,*urls=sys.argv[1:]
with sync_playwright() as p:
    b=p.webkit.launch() if eng=="webkit" else p.chromium.launch(channel="chrome")
    for u in urls:
        g=b.new_page(viewport={"width":1200,"height":850}); g.on("pageerror",lambda e:print("ERR",e)); g.goto(f"http://localhost:8203/trial.html?rounds=1&{u}"); g.wait_for_timeout(3000); g.click("#measure")
        try: g.wait_for_function("document.title==='DONE'",timeout=75000)
        except Exception: print(u,"stuck",g.evaluate("[T.pos,T.cur,T.pool.map(p=>[p.clip,p.going,p.live,p.e.readyState,p.e.paused,p.e.currentTime])]"))
        g.close()
    b.close()
