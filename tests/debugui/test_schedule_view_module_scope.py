"""Evaluate the whole rendered page script, not just individual functions.

The other JS tests extract one function at a time, which cannot see an error in
module-scope initialisation -- a `let` read by a helper that runs before the
declaration is reached throws at load and silently kills every declaration
after it, leaving a page whose functions exist but whose state does not.  That
failure looks like a working page until something touches the missing state.

Running the script under a stub DOM catches it: nothing here asserts on
behaviour, only that top-level evaluation completes.
"""

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

import pytest

from aiedbg.debugui import schedule_view as sv

VIEWS = ("aout/worklocal/schedule_view.json",
         "example/stream/worklocal/schedule_view.json")

REPO = os.path.normpath(os.path.join(os.path.dirname(__file__),
                                     "..", "..", "..", ".."))

# Enough of a browser for declarations and event wiring to run. Every property
# access lands on a callable, indexable proxy, so the script binds its handlers
# against nothing instead of tripping over a null.
STUB = r"""
const sink = new Proxy(function(){}, {
  get:(t,k)=> (k===Symbol.toPrimitive||k==='toString')?()=>'':
              (k==='length')?0:(k===Symbol.iterator)?function*(){}:sink,
  set:()=>true, apply:()=>sink, construct:()=>sink, has:()=>true,
});
globalThis.document = new Proxy({}, {get:(t,k)=>
  (k==='getElementById'||k==='querySelector'||k==='createElement')?(()=>sink):
  (k==='querySelectorAll')?(()=>[]):
  (k==='addEventListener')?(()=>{}):sink});
globalThis.window = new Proxy({}, {get:()=>sink, set:()=>true});
globalThis.navigator = {userAgent:'node'};
globalThis.localStorage = globalThis.sessionStorage =
  {getItem:()=>null, setItem:()=>{}, removeItem:()=>{}};
globalThis.fetch = ()=>Promise.resolve({json:()=>Promise.resolve({}),
                                        text:()=>Promise.resolve('')});
globalThis.setInterval = globalThis.setTimeout = ()=>0;
globalThis.requestAnimationFrame = ()=>0;
globalThis.URL = {createObjectURL:()=>'', revokeObjectURL:()=>{}};
globalThis.Blob = function(){};
globalThis.getComputedStyle = ()=>sink;
globalThis.matchMedia = ()=>({matches:false, addEventListener(){}, addListener(){}});
globalThis.location = {href:'http://x/', origin:'http://x', search:'', hash:'',
                       protocol:'http:', host:'x', reload(){}};
globalThis.history = {replaceState(){}, pushState(){}};
globalThis.alert = globalThis.confirm = ()=>true;
globalThis.EventSource = globalThis.WebSocket = function(){ return sink; };
globalThis.ResizeObserver = globalThis.MutationObserver =
  function(){ return {observe(){}, disconnect(){}}; };
"""


def _page_script(view_path):
    with open(view_path) as f:
        html = sv.render_html(json.load(f))
    m = re.search(r"<script[^>]*>([\s\S]*?)</script>", html)
    assert m, "rendered page has no script block"
    return m.group(1)


def _evaluate(script):
    """(ok, message) from evaluating `script` at top level under node."""
    node = shutil.which("node") or shutil.which("nodejs")
    if not node:
        pytest.skip("node is required to run the debug UI JS")
    tmp = tempfile.mkdtemp()
    try:
        page = os.path.join(tmp, "page.js")
        with open(page, "w") as f:
            f.write(script)
        driver = os.path.join(tmp, "run.js")
        with open(driver, "w") as f:
            f.write(STUB + "\nconst src = require('fs').readFileSync(%r,'utf8');\n"
                           "try { (0,eval)(src); console.log('OK'); }\n"
                           "catch (e) { console.log('THREW: ' + e.message); }\n"
                    % page)
        out = subprocess.run([node, driver], capture_output=True, text=True,
                             timeout=120)
        return out.stdout.strip(), out.stderr.strip()
    finally:
        shutil.rmtree(tmp)


@pytest.mark.parametrize("rel", VIEWS)
def test_page_script_evaluates_at_module_scope(rel):
    path = os.path.join(REPO, rel)
    if not os.path.exists(path):
        pytest.skip("no rendered view at %s" % rel)
    stdout, stderr = _evaluate(_page_script(path))
    assert stdout == "OK", "module-scope evaluation failed: %s\n%s" % (stdout, stderr)


def test_the_harness_would_catch_a_dead_zone_read():
    """Guard the guard: move a declaration below its module-scope reader and the
    test above must fail. Without this, a stub that silently swallows errors
    would make the check above vacuous."""
    path = os.path.join(REPO, VIEWS[0])
    if not os.path.exists(path):
        pytest.skip("no rendered view")
    script = _page_script(path)
    decl = "let ROUTING_SRC = 'static';\n"
    assert decl in script
    broken = script.replace(decl, "", 1).replace(
        "let DYNAMIC = null;", decl + "let DYNAMIC = null;", 1)
    stdout, _ = _evaluate(broken)
    assert stdout.startswith("THREW"), "harness did not catch a TDZ read"
