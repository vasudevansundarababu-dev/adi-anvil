"""Runs one custom evaluator's code on read-only inputs inside the no-network grading container.

Job on stdin (adi.custom-eval-job.v1): {"code": "...", "calls": [{"id": "...", "inputs": {...}}]}.
Result on stdout (adi.custom-eval-result.v1): the network probe, then one result or error per call.
The container runs with --network none and a read-only root; this file adds read-only inputs and a time limit.
"""

import json
import signal
import socket
import sys

JOB = "adi.custom-eval-job.v1"
RESULT = "adi.custom-eval-result.v1"
CALL_SECONDS = 5


def network_probe():
    """Blocked when no outbound connection and no name lookup succeeds."""
    attempts = []
    for host, port in (("1.1.1.1", 53), ("8.8.8.8", 443)):
        try:
            socket.create_connection((host, port), timeout=1).close()
            attempts.append(True)
        except OSError:
            attempts.append(False)
    try:
        socket.getaddrinfo("example.com", 443)
        attempts.append(True)
    except OSError:
        attempts.append(False)
    return "open" if any(attempts) else "blocked"


class ReadOnlyDict(dict):
    """A dict the code can read and test with isinstance(x, dict), but never change."""

    def _refuse(self, *args, **kwargs):
        raise TypeError("inputs are read-only")

    __setitem__ = __delitem__ = __ior__ = _refuse
    clear = pop = popitem = setdefault = update = _refuse


def freeze(value):
    if isinstance(value, dict):
        return ReadOnlyDict({key: freeze(item) for key, item in value.items()})
    if isinstance(value, list):
        return tuple(freeze(item) for item in value)
    return value


def thaw(value):
    if isinstance(value, dict):
        return {key: thaw(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [thaw(item) for item in value]
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    return str(value)


def _timeout(_signum, _frame):
    raise TimeoutError(f"evaluate ran past {CALL_SECONDS} s")


def main():
    try:
        job = json.loads(sys.stdin.buffer.read())
    except ValueError:
        job = {}
    if (
        not isinstance(job, dict)
        or job.get("schema") != JOB
        or not isinstance(job.get("code"), str)
    ):
        sys.stderr.write("schema must be adi.custom-eval-job.v1 with code")
        sys.exit(2)
    out = {"schema": RESULT, "network": network_probe(), "python": sys.version.split()[0]}
    try:
        namespace = {"__name__": "evaluator"}
        exec(compile(job["code"], "evaluator.py", "exec"), namespace)
        evaluate = namespace["evaluate"]
    except Exception as error:  # the compile failure is the result
        out["load_error"] = f"{type(error).__name__}: {error}"
        out["results"] = []
        print(json.dumps(out))
        return
    signal.signal(signal.SIGALRM, _timeout)
    results = []
    for call in job.get("calls") or []:
        signal.alarm(CALL_SECONDS)
        try:
            value = evaluate(freeze(call.get("inputs") or {}))
            results.append({"id": call.get("id"), "ok": True, "result": thaw(value)})
        except Exception as error:
            results.append(
                {"id": call.get("id"), "ok": False, "error": f"{type(error).__name__}: {error}"}
            )
        finally:
            signal.alarm(0)
    out["results"] = results
    print(json.dumps(out))


if __name__ == "__main__":
    main()
