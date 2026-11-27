import json
from importlib.metadata import version
from pathlib import Path

from . import WavedevError, chats, tools


def _error(code, message):
    return {"error": {"code": code, "message": message}}


def _dispatch(wave, chat_id, method, params):
    if not isinstance(params, dict):
        return _error(-32602, "expected object params")
    match method:
        case "initialize":
            if not isinstance(params.get("protocolVersion"), str):
                return _error(-32602, "expected protocolVersion")
            result = {"protocolVersion": params["protocolVersion"], "capabilities": {"tools": {}},
                      "serverInfo": {"name": "wavedev", "version": version("wavedev")}}
        case "ping":
            result = {}
        case "tools/list":
            role = chats.read(wave, chat_id)["role"]
            result = {"tools": tools.schemas(tools.for_role(role))}
        case "tools/call":
            if not isinstance(params.get("name"), str):
                return _error(-32602, "expected tool name")
            try:
                text = tools.call(wave, params["name"], params.get("arguments", {}), chat_id)
                failed = False
            except Exception as exc:  # one bad call must not take down the chat's tools
                text, failed = str(exc), True
            result = {"content": [{"type": "text", "text": text}], "isError": failed}
        case _:
            return _error(-32601, "method not found")
    return {"result": result}


def serve(wave: Path, chat_id: str, stdin, stdout) -> None:
    for line in stdin:
        request_id = None
        try:
            request = json.loads(line)
        except ValueError:
            response = _error(-32700, "parse error")
        else:
            if (not isinstance(request, dict) or request.get("jsonrpc") != "2.0"
                    or not isinstance(request.get("method"), str)):
                response = _error(-32600, "invalid request")
            elif "id" not in request:
                continue
            else:
                request_id = request["id"]
                try:
                    response = _dispatch(wave, chat_id, request["method"], request.get("params", {}))
                except Exception as exc:
                    response = _error(-32603, str(exc))
        print(json.dumps({"jsonrpc": "2.0", "id": request_id, **response}), file=stdout, flush=True)
