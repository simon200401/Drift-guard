"""Opt-in ACP resource trial. Requires psutil. Measures only the two owned CLI PIDs."""
import argparse
from contextlib import contextmanager, ExitStack
import json
from pathlib import Path
import statistics
import sys
import tempfile
import threading
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from eval.acp_probe import Client, Compact, fixtures, judge_prompt


def snapshot(processes):
    values = {}
    for name, proc in processes.items():
        cpu = proc.cpu_times()
        values[name] = (proc.memory_info().rss / 2**20, cpu.user + cpu.system)
    return time.monotonic(), values


def summarize(rows):
    start, before = rows[0]
    end, after = rows[-1]
    elapsed = end - start
    data = dict(seconds=round(elapsed, 3), samples=len(rows))
    for name in before:
        rss = [values[name][0] for _, values in rows]
        data[name] = dict(median_mib=round(statistics.median(rss), 2),
                          peak_mib=round(max(rss), 2),
                          cpu_pct=round(100 * (after[name][1] - before[name][1]) / elapsed, 3))
    totals = [sum(value[0] for value in values.values()) for _, values in rows]
    data["sum_median_mib"] = round(statistics.median(totals), 2)
    data["sum_peak_mib"] = round(max(totals), 2)
    return data


@contextmanager
def measure(phase, processes):
    rows = [snapshot(processes)]
    done = threading.Event()
    errors = []

    def sample():
        try:
            while not done.wait(0.25):
                rows.append(snapshot(processes))
        except Exception as exc:
            errors.append(exc)
    reader = threading.Thread(target=sample)
    reader.start()
    try:
        yield
    finally:
        done.set()
        reader.join()
    if errors:
        raise errors[0]
    rows.append(snapshot(processes))
    print(json.dumps(dict(phase=phase, **summarize(rows))), flush=True)


def run():
    import psutil
    cases = {name: payload for name, payload, _, _ in fixtures()}
    procs = {}
    with tempfile.TemporaryDirectory(prefix="dg-acp-resources-") as tmp, ExitStack() as cleanup:
        for name, case in [("A", "p02_ok"), ("B", "p02_bad")]:
            directory = Path(tmp) / name
            directory.mkdir()
            client = Client(directory)
            cleanup.callback(client.close)
            procs[name] = psutil.Process(client.proc.pid)
            with measure("warm_" + name, procs):
                client.call("initialize", dict(protocolVersion=1, clientCapabilities={},
                            clientInfo=dict(name="drift-guard-eval", version="1")))
                client.new_session()
            if name == "A":
                with measure("idle_before_audit", procs):
                    time.sleep(10)
            with measure("audit_" + case, procs):
                sid = client.new_session()
                raw = client.prompt(sid, judge_prompt(cases[case]))
                Compact.model_validate_json(raw)
            with measure("idle_" + name, procs):
                time.sleep(20)
        handles = list(procs.values())
    print(json.dumps(dict(exited=[not proc.is_running() for proc in handles])), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true", help="Start two ACP clients and run two synthetic audits.")
    if parser.parse_args().live:
        run()
    else:
        parser.print_help()
