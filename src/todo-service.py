from typing import Dict, List, Optional, Tuple
from threading import Lock
from pathlib import Path
import uuid
import json
import time

from mcp.server.fastmcp import FastMCP

mcp = FastMCP("TodoService")

# Sessions directory (each session gets its own JSON file)
BASE_DIR = Path(__file__).resolve().parent
SESSIONS_DIR = BASE_DIR / "sessions"
SESSIONS_DIR.mkdir(exist_ok=True)

# In-memory fallback store (used when no session_id is provided)
_TODOS: Dict[int, Dict] = {}
_NEXT_ID = 1
_LOCK = Lock()


def _new_id() -> int:
    global _NEXT_ID
    with _LOCK:
        nid = _NEXT_ID
        _NEXT_ID += 1
    return nid


def _session_file(session_id: str) -> Path:
    return SESSIONS_DIR / f"session-{session_id}.json"


def _init_session_data(owner: Optional[str] = None) -> Dict:
    return {"owner": owner or "", "created_at": time.time(), "next_id": 1, "todos": {}}


def _load_session(session_id: str) -> Dict:
    p = _session_file(session_id)
    if not p.exists():
        raise ValueError(f"session not found: {session_id}")
    with p.open("r", encoding="utf-8") as f:
        return json.load(f)


def _save_session(session_id: str, data: Dict) -> None:
    p = _session_file(session_id)
    with p.open("w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)


@mcp.tool()
def start_session(owner: Optional[str] = None) -> Dict:
    """Create a new session file and return its `session_id` and path.

    Claude should call this when starting a new conversation session. The
    returned `session_id` must be passed to subsequent todo tools to persist
    data into the session file.
    """
    session_id = uuid.uuid4().hex
    data = _init_session_data(owner)
    _save_session(session_id, data)
    return {"session_id": session_id, "path": str(_session_file(session_id))}


def _get_store_for_session(session_id: Optional[str]) -> Tuple[int, Dict]:
    """Return (next_id, todos_dict) for a given session_id or in-memory.

    Note: todo IDs are integers. For session files we store todos keyed by
    stringified ids; we convert back to ints when returning objects.
    """
    if not session_id:
        with _LOCK:
            return _NEXT_ID, dict(_TODOS)
    data = _load_session(session_id)
    next_id = int(data.get("next_id", 1))
    todos = {int(k): v for k, v in data.get("todos", {}).items()}
    return next_id, todos


def _save_store_for_session(session_id: Optional[str], next_id: int, todos: Dict[int, Dict]) -> None:
    if not session_id:
        # write to in-memory store
        with _LOCK:
            global _NEXT_ID, _TODOS
            _NEXT_ID = next_id
            _TODOS = dict(todos)
        return
    data = _load_session(session_id)
    data["next_id"] = next_id
    # convert keys to strings for JSON
    data["todos"] = {str(k): v for k, v in todos.items()}
    _save_session(session_id, data)


@mcp.tool()
def create_todo(title: str, description: str = "", session_id: Optional[str] = None) -> Dict:
    """Create a new todo in the specified session (or in-memory if none).

    Returns the created todo dict.
    """
    next_id, todos = _get_store_for_session(session_id)
    tid = int(next_id)
    todo = {"id": tid, "title": title, "description": description, "done": False}
    todos[tid] = todo
    next_id = tid + 1
    _save_store_for_session(session_id, next_id, todos)
    return todo


@mcp.tool()
def list_todos(session_id: Optional[str] = None) -> List[Dict]:
    """Return list of all todos for a session or in-memory."""
    _, todos = _get_store_for_session(session_id)
    return list(todos.values())


@mcp.tool()
def get_todo(id: int, session_id: Optional[str] = None) -> Optional[Dict]:
    """Get a single todo by id for a session or in-memory."""
    _, todos = _get_store_for_session(session_id)
    return todos.get(id)


@mcp.tool()
def update_todo(id: int, title: Optional[str] = None, description: Optional[str] = None, done: Optional[bool] = None, session_id: Optional[str] = None) -> Optional[Dict]:
    """Update fields on a todo in a session. Returns updated todo or None."""
    next_id, todos = _get_store_for_session(session_id)
    todo = todos.get(id)
    if not todo:
        return None
    if title is not None:
        todo["title"] = title
    if description is not None:
        todo["description"] = description
    if done is not None:
        todo["done"] = bool(done)
    todos[id] = todo
    _save_store_for_session(session_id, next_id, todos)
    return todo


@mcp.tool()
def delete_todo(id: int, session_id: Optional[str] = None) -> bool:
    """Delete todo by id for a session. Returns True if deleted."""
    next_id, todos = _get_store_for_session(session_id)
    existed = todos.pop(id, None) is not None
    _save_store_for_session(session_id, next_id, todos)
    return existed


@mcp.tool()
def clear_todos(session_id: Optional[str] = None) -> int:
    """Remove all todos for a session and return how many were deleted."""
    _, todos = _get_store_for_session(session_id)
    n = len(todos)
    todos.clear()
    _save_store_for_session(session_id, 1, todos)
    return n


@mcp.resource("todo://{id}")
def todo_resource(id: int) -> Optional[Dict]:
    """Resource-style access to a single todo (falls back to in-memory store).

    Note: This resource does not accept a session_id. For session-aware
    access use the tools with the `session_id` parameter.
    """
    return get_todo(id)


@mcp.prompt()
def summarize_todos(session_id: Optional[str] = None) -> str:
    """Return a short human-readable summary of current todos for a session."""
    todos = list_todos(session_id=session_id)
    if not todos:
        return "You have no todos."
    lines = [f"{t['id']}: {'[x]' if t['done'] else '[ ]'} {t['title']}" for t in todos]
    return "\n".join(lines)

if __name__ == "__main__":
    import sys, traceback
    try:
        mcp.run(transport="stdio")
    except Exception as e:
        print(f"Error: {e}", file=sys.stderr)
        traceback.print_exc(file=sys.stderr)
        raise
