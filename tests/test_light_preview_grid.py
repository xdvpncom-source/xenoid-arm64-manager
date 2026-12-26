"""Exercise the browser capture scheduler without a browser or live device."""
from pathlib import Path
import shutil
import subprocess
import unittest


SOURCE = Path(__file__).resolve().parents[1] / "addons/light-preview/live-grid.js"
NODE = shutil.which("node")
HARNESS = r"""
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const source = fs.readFileSync(process.argv[1], 'utf8');
const scenario = process.argv[2];

async function flush() { for (let i = 0; i < 12; i++) await Promise.resolve(); }
function clock() {
  let time = 0, serial = 0;
  const timers = new Map();
  return {
    now: () => time,
    setTimer(fn, delay) { const id = ++serial; timers.set(id, {at:time + delay, fn}); return id; },
    clearTimer(id) { timers.delete(id); },
    async advance(amount) {
      const end = time + amount;
      while (true) {
        const next = [...timers.entries()].filter(([, t]) => t.at <= end)
          .sort((a,b) => a[1].at - b[1].at || a[0] - b[0])[0];
        if (!next) break;
        time = next[1].at; timers.delete(next[0]); next[1].fn(); await flush();
      }
      time = end; await flush();
    },
  };
}
function element() {
  const events = {};
  return {textContent:'', hidden:false, events, append(){}, remove(){}, removeAttribute(){},
    setAttribute(){}, classList:{toggle(){}}, addEventListener(k,fn){events[k]=fn;}};
}
function runtime() {
  const tick = clock(), events = {}, calls = [], results = [], active = new Map();
  let maxActive = 0, maxHostActive = 0;
  const document = {hidden:false, addEventListener(k,fn){events[k]=fn;}};
  const context = {AbortController, console, Blob, atob, URL,
    performance:{now:tick.now}, setTimeout:tick.setTimer, clearTimeout:tick.clearTimer,
    setInterval:()=>1, clearInterval(){}, document, window:{addEventListener(){}}};
  vm.runInNewContext(source, context);
  const api = context.XenoidLiveGrid;
  const capture = (group, {signal}) => {
    active.set(group.hostKey, (active.get(group.hostKey) || 0) + 1);
    maxHostActive = Math.max(maxHostActive, active.get(group.hostKey));
    maxActive = Math.max(maxActive, [...active.values()].reduce((a,b)=>a+b,0));
    return new Promise((resolve,reject) => {
      let done = false;
      const finish = (ok,value) => {
        if (done) return; done = true;
        active.set(group.hostKey,active.get(group.hostKey)-1);
        ok ? resolve(value) : reject(value);
      };
      const call = {group, signal, at:tick.now(), resolve:v=>finish(true,v)};
      calls.push(call);
      signal.addEventListener('abort',()=>finish(false,new Error('aborted')),{once:true});
    });
  };
  const scheduler = api.createScheduler({capture,onResult:(g,r)=>results.push(r),
    now:tick.now,setTimer:tick.setTimer,clearTimer:tick.clearTimer});
  return {api,tick,events,document,calls,results,capture,scheduler,
    maxActive:()=>maxActive,maxHostActive:()=>maxHostActive};
}
function entry(host,id=1,identity='original') {
  return {key:`${host}:${id}`,hostKey:String(host),enabled:true,identity,
    name:`phone-${id}`,hostName:`host-${host}`,device:{id},host:{id:host}};
}

(async () => {
  const r = runtime(), {api,tick,scheduler,calls} = r;
  if (scenario === 'defaults') {
    assert.equal(api.INTERVAL_MS,10000); assert.equal(api.MAX_BATCHES,4);
    assert.equal(api.BATCH_SIZE,6);
    assert(source.includes('فاصلهٔ تصاویر هر دستگاه ۱۰ ثانیه'));
  } else if (scenario === 'interval') {
    scheduler.setEntries([entry(1)]); scheduler.setActive(true); await flush();
    assert.equal(calls.length,1); calls[0].resolve('first'); await flush();
    await tick.advance(9999); assert.equal(calls.length,1);
    await tick.advance(1); assert.equal(calls.length,2);
    assert.equal(calls[1].at-calls[0].at,10000);
  } else if (scenario === 'bounded') {
    scheduler.setEntries(Array.from({length:6},(_,i)=>entry(i+1)));
    scheduler.setActive(true); await flush(); await tick.advance(10000);
    assert.equal(calls.length,4); assert.equal(scheduler.snapshot().pending,4);
    calls[0].resolve('free-slot'); await flush();
    assert.equal(calls.length,5); assert.equal(r.maxActive(),4);
  } else if (scenario === 'same_host') {
    scheduler.setEntries(Array.from({length:7},(_,i)=>entry(1,i+1)));
    scheduler.setActive(true); await flush(); await tick.advance(10000);
    assert.equal(calls.length,1); assert.equal(calls[0].group.entries.length,6);
    calls[0].resolve('first-batch'); await flush();
    assert.equal(calls.length,2); assert.equal(calls[1].group.entries.length,1);
    assert.equal(r.maxHostActive(),1);
  } else if (scenario === 'identity') {
    scheduler.setEntries([entry(1)]); scheduler.setActive(true); await flush();
    scheduler.setEntries([entry(1,1,'replacement')]); await flush();
    assert.equal(calls[0].signal.aborted,true);
    calls[0].resolve('stale-result'); await flush();
    assert.equal(r.results.length,0);
    await tick.advance(10000); assert.equal(calls.length,2);
    assert.equal(calls[1].group.entries[0].identity,'replacement');
    calls[1].resolve('fresh-result'); await flush();
    assert.deepEqual(r.results,['fresh-result']);
  } else if (scenario === 'hidden') {
    const mounted = api.mount({container:element(),toggle:element(),status:element(),empty:element(),
      capture:r.capture,make:element,describe:e=>e,formatTime:()=>''});
    mounted.update([entry(1)]); mounted.show(true); await flush();
    assert.equal(calls.length,1);
    r.document.hidden=true; r.events.visibilitychange(); await flush();
    assert.equal(calls[0].signal.aborted,true);
    await tick.advance(30000); assert.equal(calls.length,1);
    r.document.hidden=false; r.events.visibilitychange(); await flush();
    assert.equal(calls.length,2);
    mounted.reset(); await flush();
  } else throw new Error('Unknown scenario');
  scheduler.setActive(false); await flush();
})().catch(error=>{console.error(error.stack);process.exitCode=1;});
"""


@unittest.skipUnless(NODE, "Node.js is required for browser scheduler tests")
class LightPreviewGridTests(unittest.TestCase):
    def run_scenario(self, name):
        result = subprocess.run([NODE, "-e", HARNESS, str(SOURCE), name],
                                text=True, capture_output=True, timeout=15)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_lower_load_defaults_and_status_label(self):
        self.run_scenario("defaults")

    def test_each_device_waits_ten_seconds_between_captures(self):
        self.run_scenario("interval")

    def test_at_most_four_batches_are_in_flight(self):
        self.run_scenario("bounded")

    def test_one_host_cannot_overlap_its_device_batches(self):
        self.run_scenario("same_host")

    def test_old_runtime_result_is_discarded(self):
        self.run_scenario("identity")

    def test_hidden_page_aborts_and_pauses_capture_until_visible(self):
        self.run_scenario("hidden")


if __name__ == "__main__":
    unittest.main()
