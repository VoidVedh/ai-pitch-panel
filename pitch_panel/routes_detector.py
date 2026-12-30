"""Prefix-aware static route detection across FastAPI, Flask, Express, Django, Spring, PHP/Laravel, and Next.js.

Never executes submitted repository code. Unresolved router prefixes or dynamic path
parameters are explicitly marked unresolved and must remain "untested" (never probed).
"""

from __future__ import annotations

import ast
import posixpath
import re
from pathlib import Path
from typing import Any

RISKY_GET_SEGMENTS = {
    "logout",
    "log-out",
    "log_out",
    "signout",
    "sign-out",
    "sign_out",
    "delete",
    "remove",
    "destroy",
    "drop",
    "reset",
    "clear",
    "purge",
    "revoke",
    "cancel",
    "unsubscribe",
    "disable",
    "deactivate",
    "ban",
    "kill",
    "shutdown",
    "restart",
    "trigger",
    "execute",
    "exec",
    "seed",
    "migrate",
    "approve",
    "reject",
    "confirm",
    "activate",
    "verify",
    "charge",
    "pay",
    "refund",
}

_DYNAMIC_PATH_RE = re.compile(r"(\{[^}]*\}|<[^>]*>|:[A-Za-z_]\w*|\*)")
_HTTP_METHODS = {"get", "post", "put", "delete", "patch", "head", "options"}


def join_url_paths(*parts: str) -> str:
    cleaned = []
    for p in parts:
        if not p:
            continue
        p = p.strip()
        if not p or p == "/":
            continue
        cleaned.append(p.strip("/"))
    if not cleaned:
        return "/"
    return "/" + "/".join(cleaned)


def classify_route_risk(method: str, path: str, prefix_resolved: bool) -> tuple[str, str]:
    m = method.lower()
    if not prefix_resolved:
        return "untestable", "Router prefix could not be statically resolved; kept untested"
    if m not in ("get", "route", "head"):
        return "side_effect", f"Non-read-only HTTP {m.upper()} method; skipped during GET probing"
    if _DYNAMIC_PATH_RE.search(path):
        return "untestable", "Route contains dynamic path parameters"
    segments = [seg.lower() for seg in path.strip("/").split("/") if seg]
    for seg in segments:
        if seg in RISKY_GET_SEGMENTS or any(seg.startswith(r + "-") or seg.startswith(r + "_") for r in RISKY_GET_SEGMENTS):
            return "side_effect", f"GET path segment '{seg}' may trigger side effects; explicit approval required"
    return "safe", ""


def _make_feature(
    method: str,
    path: str,
    evidence: str,
    framework: str,
    prefix_resolved: bool = True,
    unresolved_reason: str = "",
) -> dict[str, Any]:
    norm_path = join_url_paths(path) if path else "/"
    risk_level, risk_warning = classify_route_risk(method, norm_path, prefix_resolved)
    if not prefix_resolved and unresolved_reason:
        risk_warning = unresolved_reason
    display_name = f"{method.upper()} {norm_path}"
    if not prefix_resolved:
        display_name += " [prefix unresolved]"
    return {
        "name": display_name,
        "evidence": evidence,
        "method": method.lower(),
        "path": norm_path,
        "framework": framework,
        "prefix_resolved": prefix_resolved,
        "unresolved_reason": unresolved_reason,
        "risk_level": risk_level,
        "risk_warning": risk_warning,
        "approved": False,
        "status": "untested",
        "measured_status": "untested",
        "employee_override": None,
    }


def _const_str(node: ast.AST | None, constants: dict[str, str]) -> tuple[str | None, bool]:
    if node is None:
        return None, True
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value, True
    if isinstance(node, ast.Name) and node.id in constants:
        return constants[node.id], True
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        left, l_ok = _const_str(node.left, constants)
        right, r_ok = _const_str(node.right, constants)
        if l_ok and r_ok and left is not None and right is not None:
            return left + right, True
    if isinstance(node, ast.JoinedStr):
        parts = []
        for v in node.values:
            if isinstance(v, ast.Constant) and isinstance(v.value, str):
                parts.append(v.value)
            elif isinstance(v, ast.FormattedValue):
                inner, ok = _const_str(v.value, constants)
                if ok and inner is not None:
                    parts.append(inner)
                else:
                    return None, False
            else:
                return None, False
        return "".join(parts), True
    return None, False


def _call_name(node: ast.AST) -> str:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        base = _call_name(node.value)
        return f"{base}.{node.attr}" if base else node.attr
    return ""


def _resolve_py_module(current_file: str, module: str | None, level: int, all_py_modules: dict[str, str]) -> str | None:
    cur_parts = Path(current_file).with_suffix("").parts
    cur_pkg = list(cur_parts[:-1])
    if level > 0:
        up = level - 1
        base = cur_pkg[: len(cur_pkg) - up] if up <= len(cur_pkg) else []
        mod_parts = module.split(".") if module else []
        dotted = ".".join(base + mod_parts)
    else:
        dotted = module or ""
    if not dotted:
        return None
    if dotted in all_py_modules:
        return all_py_modules[dotted]
    for mod_name, fpath in all_py_modules.items():
        if mod_name == dotted or mod_name.endswith("." + dotted):
            return fpath
    return None


def _detect_python_routes(files: dict[str, str]) -> list[dict[str, Any]]:
    py_files = {k: v for k, v in files.items() if k.endswith(".py")}
    if not py_files:
        return []

    all_py_modules: dict[str, str] = {}
    for fpath in py_files:
        p = Path(fpath)
        parts = list(p.with_suffix("").parts)
        if parts and parts[-1] == "__init__":
            parts = parts[:-1]
        if parts:
            all_py_modules[".".join(parts)] = fpath

    objects: dict[tuple[str, str], dict[str, Any]] = {}
    routes_by_obj: dict[tuple[str, str], list[dict[str, Any]]] = {}
    mounts: list[dict[str, Any]] = []
    imports_map: dict[str, dict[str, tuple]] = {}
    parsed_trees: dict[str, ast.AST] = {}
    file_constants: dict[str, dict[str, str]] = {}

    for fpath, source in py_files.items():
        try:
            tree = ast.parse(source, filename=fpath)
        except SyntaxError:
            continue
        parsed_trees[fpath] = tree
        constants: dict[str, str] = {}
        file_constants[fpath] = constants
        imports_map[fpath] = {}

        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    target = _resolve_py_module(fpath, alias.name, 0, all_py_modules)
                    local = alias.asname or alias.name.split(".")[0]
                    if target:
                        imports_map[fpath][local] = ("module", target)
            elif isinstance(node, ast.ImportFrom):
                target_mod = _resolve_py_module(fpath, node.module, node.level or 0, all_py_modules)
                for alias in node.names:
                    local = alias.asname or alias.name
                    if alias.name == "*":
                        continue
                    sub_dotted = f"{node.module}.{alias.name}" if node.module else alias.name
                    sub_target = _resolve_py_module(fpath, sub_dotted, node.level or 0, all_py_modules)
                    if sub_target:
                        imports_map[fpath][local] = ("module", sub_target)
                    elif target_mod:
                        imports_map[fpath][local] = ("symbol", target_mod, alias.name)

        for node in ast.walk(tree):
            if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
                var = node.targets[0].id
                if isinstance(node.value, ast.Constant) and isinstance(node.value.value, str):
                    constants[var] = node.value.value
                elif isinstance(node.value, ast.Call):
                    short = _call_name(node.value.func).split(".")[-1]
                    if short == "FastAPI":
                        kw = {k.arg: k.value for k in node.value.keywords if k.arg}
                        rp, ok = _const_str(kw.get("root_path"), constants)
                        objects[(fpath, var)] = {"kind": "fastapi_app", "prefix": rp or "", "prefix_resolved": ok}
                    elif short == "APIRouter":
                        kw = {k.arg: k.value for k in node.value.keywords if k.arg}
                        pref, ok = _const_str(kw.get("prefix"), constants)
                        objects[(fpath, var)] = {"kind": "fastapi_router", "prefix": pref or "", "prefix_resolved": ok}
                    elif short == "Flask":
                        objects[(fpath, var)] = {"kind": "flask_app", "prefix": "", "prefix_resolved": True}
                    elif short == "Blueprint":
                        kw = {k.arg: k.value for k in node.value.keywords if k.arg}
                        pref, ok = _const_str(kw.get("url_prefix"), constants)
                        objects[(fpath, var)] = {"kind": "flask_bp", "prefix": pref or "", "prefix_resolved": ok}

        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                for dec in node.decorator_list:
                    if not isinstance(dec, ast.Call) or not isinstance(dec.func, ast.Attribute):
                        continue
                    method_attr = dec.func.attr.lower()
                    if method_attr not in (_HTTP_METHODS | {"route", "api_route"}):
                        continue
                    owner = _call_name(dec.func.value)
                    if not owner or "." in owner:
                        continue
                    kw = {k.arg: k.value for k in dec.keywords if k.arg}
                    path_node = dec.args[0] if dec.args else (kw.get("path") or kw.get("rule"))
                    route_path, path_ok = _const_str(path_node, constants)
                    if not path_ok or route_path is None:
                        routes_by_obj.setdefault((fpath, owner), []).append(
                            {"method": "get" if method_attr in ("route", "api_route") else method_attr, "path": "/<dynamic>", "line": dec.lineno, "path_resolved": False}
                        )
                        continue
                    methods = [method_attr]
                    if method_attr in ("route", "api_route"):
                        m_node = kw.get("methods")
                        if isinstance(m_node, (ast.List, ast.Tuple, ast.Set)):
                            extracted = [elt.value.lower() for elt in m_node.elts if isinstance(elt, ast.Constant) and isinstance(elt.value, str)]
                            methods = extracted or ["get"]
                        else:
                            methods = ["get"]
                    for m in methods:
                        routes_by_obj.setdefault((fpath, owner), []).append({"method": m, "path": route_path, "line": dec.lineno, "path_resolved": True})

    def _resolve_ref(fpath: str, arg_node: ast.AST) -> tuple[str, str] | None:
        if isinstance(arg_node, ast.Name):
            if (fpath, arg_node.id) in objects or (fpath, arg_node.id) in routes_by_obj:
                return (fpath, arg_node.id)
            imp = imports_map.get(fpath, {}).get(arg_node.id)
            if imp and imp[0] == "symbol":
                return (imp[1], imp[2])
        elif isinstance(arg_node, ast.Attribute) and isinstance(arg_node.value, ast.Name):
            imp = imports_map.get(fpath, {}).get(arg_node.value.id)
            if imp and imp[0] == "module":
                return (imp[1], arg_node.attr)
        return None

    for fpath, tree in parsed_trees.items():
        constants = file_constants[fpath]
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Attribute):
                continue
            attr = node.func.attr
            if attr not in ("include_router", "register_blueprint"):
                continue
            parent_name = _call_name(node.func.value)
            if not parent_name or "." in parent_name or not node.args:
                continue
            child_ref = _resolve_ref(fpath, node.args[0])
            if not child_ref:
                continue
            kw = {k.arg: k.value for k in node.keywords if k.arg}
            pref_key = "prefix" if attr == "include_router" else "url_prefix"
            pref, ok = _const_str(kw.get(pref_key), constants)
            mounts.append(
                {
                    "parent": (fpath, parent_name),
                    "child": child_ref,
                    "prefix": pref,
                    "prefix_resolved": ok,
                    "kind": "fastapi" if attr == "include_router" else "flask",
                }
            )

    resolved_prefixes: dict[tuple[str, str], list[tuple[str, bool, str]]] = {}
    for obj_key, meta in objects.items():
        if meta["kind"] == "fastapi_app":
            resolved_prefixes[obj_key] = [(meta["prefix"], meta["prefix_resolved"], "fastapi")]
        elif meta["kind"] == "flask_app":
            resolved_prefixes[obj_key] = [("", True, "flask")]

    mounts_by_parent: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for m in mounts:
        mounts_by_parent.setdefault(m["parent"], []).append(m)

    for _ in range(8):
        changed = False
        for parent_key, child_mounts in mounts_by_parent.items():
            parent_entries = resolved_prefixes.get(parent_key)
            if not parent_entries:
                continue
            for m in child_mounts:
                child_key = m["child"]
                child_meta = objects.get(child_key, {})
                child_own_prefix = child_meta.get("prefix", "")
                child_own_ok = child_meta.get("prefix_resolved", True)
                for p_pref, p_ok, fw in parent_entries:
                    if m["kind"] == "fastapi":
                        combined_ok = p_ok and m["prefix_resolved"] and child_own_ok
                        combined_pref = join_url_paths(p_pref, m["prefix"] or "", child_own_prefix) if combined_ok else ""
                    else:
                        eff_child = m["prefix"] if m["prefix"] is not None else child_own_prefix
                        eff_child_ok = m["prefix_resolved"] if m["prefix"] is not None else child_own_ok
                        combined_ok = p_ok and eff_child_ok
                        combined_pref = join_url_paths(p_pref, eff_child or "") if combined_ok else ""
                    entry = (combined_pref, combined_ok, fw)
                    existing = resolved_prefixes.setdefault(child_key, [])
                    if entry not in existing:
                        existing.append(entry)
                        changed = True
        if not changed:
            break

    features: list[dict[str, Any]] = []
    seen_features: set[tuple[str, str, str]] = set()

    for obj_key, rlist in routes_by_obj.items():
        fpath, var = obj_key
        meta = objects.get(obj_key)
        entries = resolved_prefixes.get(obj_key)
        if entries:
            for pref, pref_ok, fw in entries:
                for r in rlist:
                    ok = pref_ok and r["path_resolved"]
                    full_path = join_url_paths(pref, r["path"]) if ok else r["path"]
                    reason = "" if ok else "Dynamic router prefix or route path could not be statically resolved"
                    sig = (r["method"], full_path, f"{fpath}:{r['line']}")
                    if sig not in seen_features:
                        seen_features.add(sig)
                        features.append(_make_feature(r["method"], full_path, f"{fpath}:{r['line']}", fw, prefix_resolved=ok, unresolved_reason=reason))
        elif meta and meta["kind"] in ("fastapi_router", "flask_bp"):
            fw = "fastapi" if meta["kind"] == "fastapi_router" else "flask"
            own_pref = meta.get("prefix", "")
            for r in rlist:
                local_path = join_url_paths(own_pref, r["path"]) if meta.get("prefix_resolved", True) else r["path"]
                sig = (r["method"], local_path, f"{fpath}:{r['line']}")
                if sig not in seen_features:
                    seen_features.add(sig)
                    features.append(
                        _make_feature(
                            r["method"],
                            local_path,
                            f"{fpath}:{r['line']}",
                            fw,
                            prefix_resolved=False,
                            unresolved_reason=f"Router/Blueprint '{var}' mount point not found in repository; prefix may be incomplete",
                        )
                    )
        elif var in ("app", "application"):
            for r in rlist:
                sig = (r["method"], r["path"], f"{fpath}:{r['line']}")
                if sig not in seen_features:
                    seen_features.add(sig)
                    features.append(_make_feature(r["method"], r["path"], f"{fpath}:{r['line']}", "python", prefix_resolved=r["path_resolved"]))
        else:
            for r in rlist:
                sig = (r["method"], r["path"], f"{fpath}:{r['line']}")
                if sig not in seen_features:
                    seen_features.add(sig)
                    features.append(
                        _make_feature(
                            r["method"],
                            r["path"],
                            f"{fpath}:{r['line']}",
                            "python",
                            prefix_resolved=False,
                            unresolved_reason=f"Could not resolve router prefix for '{var}'",
                        )
                    )

    # Django urls.py with cross-file include() prefix resolution!
    features.extend(_detect_django_routes(py_files, all_py_modules, parsed_trees, file_constants))
    return features


def _detect_django_routes(
    py_files: dict[str, str],
    all_py_modules: dict[str, str],
    parsed_trees: dict[str, ast.AST],
    file_constants: dict[str, dict[str, str]],
) -> list[dict[str, Any]]:
    url_files = {f: parsed_trees[f] for f in py_files if f.endswith("urls.py") and f in parsed_trees}
    if not url_files:
        return []

    includes: list[tuple[str, str, str]] = []  # (parent_file, prefix, child_file)
    direct_routes: dict[str, list[tuple[str, int]]] = {}

    for fpath, tree in url_files.items():
        consts = file_constants.get(fpath, {})
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            cname = _call_name(node.func).split(".")[-1]
            if cname not in ("path", "re_path") or len(node.args) < 2:
                continue
            seg, ok = _const_str(node.args[0], consts)
            if not ok or seg is None:
                continue
            # Clean regex anchors for re_path
            clean_seg = seg.lstrip("^").rstrip("$")
            target_arg = node.args[1]
            if isinstance(target_arg, ast.Call) and _call_name(target_arg.func).split(".")[-1] == "include":
                if target_arg.args:
                    mod_str, mok = _const_str(target_arg.args[0], consts)
                    if mok and mod_str:
                        child_file = _resolve_py_module(fpath, mod_str, 0, all_py_modules)
                        if child_file:
                            includes.append((fpath, clean_seg, child_file))
            else:
                direct_routes.setdefault(fpath, []).append((clean_seg, node.lineno))

    child_files = {c for _, _, c in includes}
    prefixes_by_file: dict[str, list[tuple[str, bool]]] = {}
    for fpath in url_files:
        if fpath not in child_files:
            # Root urls.py if never included elsewhere
            is_likely_root = Path(fpath).parts[:-1] == () or len(Path(fpath).parts) <= 2 or any(p == fpath for p, _, _ in includes)
            prefixes_by_file[fpath] = [("", is_likely_root)]

    for _ in range(6):
        changed = False
        for parent, seg, child in includes:
            for p_pref, p_ok in prefixes_by_file.get(parent, []):
                entry = (join_url_paths(p_pref, seg), p_ok)
                lst = prefixes_by_file.setdefault(child, [])
                if entry not in lst:
                    lst.append(entry)
                    changed = True
        if not changed:
            break

    features: list[dict[str, Any]] = []
    for fpath, rlist in direct_routes.items():
        entries = prefixes_by_file.get(fpath) or [("", False)]
        for pref, ok in entries:
            for seg, line_no in rlist:
                full = join_url_paths(pref, seg)
                features.append(
                    _make_feature(
                        "get",
                        full,
                        f"{fpath}:{line_no}",
                        "django",
                        prefix_resolved=ok,
                        unresolved_reason="" if ok else "Django urls.py mount prefix could not be resolved",
                    )
                )
    return features


# ---------------- Express (JS / TS) prefix-aware detector ----------------

_JS_EXTS = (".js", ".ts", ".mjs", ".cjs", ".jsx", ".tsx")
_JS_CONST_STR_RE = re.compile(r"""(?:const|let|var)\s+([A-Za-z_$]\w*)\s*=\s*['"]([^'"]*)['"]""")
_JS_APP_DECL_RE = re.compile(r"""(?:const|let|var)\s+([A-Za-z_$]\w*)\s*=\s*express\s*\(\s*\)""")
_JS_ROUTER_DECL_RE = re.compile(r"""(?:const|let|var)\s+([A-Za-z_$]\w*)\s*=\s*(?:express\.)?Router\s*\(""")
_JS_REQUIRE_RE = re.compile(r"""(?:const|let|var)\s+([A-Za-z_$]\w*)\s*=\s*require\(\s*['"]([^'"]+)['"]\s*\)""")
_JS_IMPORT_DEF_RE = re.compile(r"""import\s+([A-Za-z_$]\w*)\s+from\s+['"]([^'"]+)['"]""")
_JS_IMPORT_NAMED_RE = re.compile(r"""import\s*\{([^}]+)\}\s*from\s+['"]([^'"]+)['"]""")
_JS_USE_STR_RE = re.compile(r"""([A-Za-z_$]\w*)\.use\(\s*(['"][^'"]+['"])\s*,\s*(?:[^)]*?,\s*)?([A-Za-z_$]\w*)\s*\)""")
_JS_USE_DYN_RE = re.compile(r"""([A-Za-z_$]\w*)\.use\(\s*([A-Za-z_$][\w.$]*)\s*,\s*([A-Za-z_$]\w*)\s*\)""")
_JS_ROUTE_CALL_RE = re.compile(r"""([A-Za-z_$]\w*)\.(get|post|put|delete|patch|head|options|all)\(\s*(['"]([^'"]*)['"]|([A-Za-z_$][\w.$]*))""")
_JS_CHAIN_ROUTE_RE = re.compile(r"""([A-Za-z_$]\w*)\.route\(\s*['"]([^'"]*)['"]\s*\)((?:\s*\.(?:get|post|put|delete|patch)\([^)]*\))+)""")
_JS_EXPORT_DEF_RE = re.compile(r"""(?:module\.exports\s*=\s*|export\s+default\s+)([A-Za-z_$]\w*)""")


def _resolve_js_import(current_file: str, rel_spec: str, js_files: set[str]) -> str | None:
    if not rel_spec.startswith("."):
        return None
    base_dir = posixpath.dirname(current_file)
    joined = posixpath.normpath(posixpath.join(base_dir, rel_spec))
    candidates = [joined] + [joined + ext for ext in _JS_EXTS] + [posixpath.join(joined, "index" + ext) for ext in _JS_EXTS]
    for cand in candidates:
        cand_clean = cand.lstrip("./")
        if cand_clean in js_files:
            return cand_clean
    return None


def _detect_express_routes(files: dict[str, str]) -> list[dict[str, Any]]:
    js_files = {k: v for k, v in files.items() if k.endswith(_JS_EXTS)}
    if not js_files:
        return []
    js_set = set(js_files.keys())

    apps: set[tuple[str, str]] = set()
    routers: set[tuple[str, str]] = set()
    default_exports: dict[str, str] = {}
    imports: dict[str, dict[str, tuple[str, str | None]]] = {}
    constants: dict[str, dict[str, str]] = {}
    routes_by_obj: dict[tuple[str, str], list[dict[str, Any]]] = {}
    mounts: list[dict[str, Any]] = []

    for fpath, text in js_files.items():
        constants[fpath] = {m.group(1): m.group(2) for m in _JS_CONST_STR_RE.finditer(text)}
        imports[fpath] = {}
        for m in _JS_APP_DECL_RE.finditer(text):
            apps.add((fpath, m.group(1)))
        for m in _JS_ROUTER_DECL_RE.finditer(text):
            routers.add((fpath, m.group(1)))
        em = _JS_EXPORT_DEF_RE.search(text)
        if em:
            default_exports[fpath] = em.group(1)

        for m in _JS_REQUIRE_RE.finditer(text):
            tgt = _resolve_js_import(fpath, m.group(2), js_set)
            if tgt:
                imports[fpath][m.group(1)] = (tgt, None)
        for m in _JS_IMPORT_DEF_RE.finditer(text):
            tgt = _resolve_js_import(fpath, m.group(2), js_set)
            if tgt:
                imports[fpath][m.group(1)] = (tgt, None)
        for m in _JS_IMPORT_NAMED_RE.finditer(text):
            tgt = _resolve_js_import(fpath, m.group(2), js_set)
            if tgt:
                for piece in m.group(1).split(","):
                    piece = piece.strip()
                    if not piece:
                        continue
                    orig, alias = [p.strip() for p in piece.split(" as ", 1)] if " as " in piece else (piece, piece)
                    imports[fpath][alias] = (tgt, orig)

        for m in _JS_ROUTE_CALL_RE.finditer(text):
            owner, method, _raw, lit_path, dyn_ident = m.groups()
            if owner in ("axios", "http", "https", "client", "fetch", "request", "supertest", "cy"):
                continue
            line_no = text[: m.start()].count("\n") + 1
            if lit_path is not None:
                if not lit_path.startswith("/") and lit_path != "":
                    continue
                routes_by_obj.setdefault((fpath, owner), []).append({"method": method, "path": lit_path or "/", "line": line_no, "path_resolved": True})
            elif dyn_ident:
                if dyn_ident in constants[fpath]:
                    routes_by_obj.setdefault((fpath, owner), []).append({"method": method, "path": constants[fpath][dyn_ident], "line": line_no, "path_resolved": True})
                elif (fpath, owner) in apps or (fpath, owner) in routers:
                    routes_by_obj.setdefault((fpath, owner), []).append({"method": method, "path": "/<dynamic>", "line": line_no, "path_resolved": False})

        for m in _JS_CHAIN_ROUTE_RE.finditer(text):
            owner, path, chain = m.groups()
            line_no = text[: m.start()].count("\n") + 1
            for cm in re.finditer(r"\.(get|post|put|delete|patch)\(", chain):
                routes_by_obj.setdefault((fpath, owner), []).append({"method": cm.group(1), "path": path, "line": line_no, "path_resolved": True})

    def _resolve_js_ref(fpath: str, var: str) -> tuple[str, str] | None:
        if (fpath, var) in routers or (fpath, var) in routes_by_obj:
            return (fpath, var)
        imp = imports.get(fpath, {}).get(var)
        if imp:
            tgt_file, sym = imp
            if sym is None:
                exp_name = default_exports.get(tgt_file)
                if exp_name:
                    return (tgt_file, exp_name)
                file_routers = [r for r in routers if r[0] == tgt_file]
                if len(file_routers) == 1:
                    return file_routers[0]
            else:
                return (tgt_file, sym)
        return None

    for fpath, text in js_files.items():
        for m in _JS_USE_STR_RE.finditer(text):
            parent_var, raw_prefix, child_var = m.groups()
            child_ref = _resolve_js_ref(fpath, child_var)
            if child_ref:
                mounts.append({"parent": (fpath, parent_var), "child": child_ref, "prefix": raw_prefix[1:-1], "prefix_resolved": True})
        for m in _JS_USE_DYN_RE.finditer(text):
            parent_var, pref_ident, child_var = m.groups()
            child_ref = _resolve_js_ref(fpath, child_var)
            if child_ref:
                if pref_ident in constants[fpath]:
                    mounts.append({"parent": (fpath, parent_var), "child": child_ref, "prefix": constants[fpath][pref_ident], "prefix_resolved": True})
                else:
                    mounts.append({"parent": (fpath, parent_var), "child": child_ref, "prefix": "", "prefix_resolved": False})

    resolved_prefixes: dict[tuple[str, str], list[tuple[str, bool]]] = {app_key: [("", True)] for app_key in apps}
    mounts_by_parent: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for m in mounts:
        mounts_by_parent.setdefault(m["parent"], []).append(m)

    for _ in range(8):
        changed = False
        for parent_key, child_mounts in mounts_by_parent.items():
            parent_entries = resolved_prefixes.get(parent_key)
            if not parent_entries:
                continue
            for m in child_mounts:
                for p_pref, p_ok in parent_entries:
                    ok = p_ok and m["prefix_resolved"]
                    pref = join_url_paths(p_pref, m["prefix"]) if ok else ""
                    entry = (pref, ok)
                    existing = resolved_prefixes.setdefault(m["child"], [])
                    if entry not in existing:
                        existing.append(entry)
                        changed = True
        if not changed:
            break

    features: list[dict[str, Any]] = []
    seen: set[tuple[str, str, str]] = set()
    for obj_key, rlist in routes_by_obj.items():
        fpath, var = obj_key
        entries = resolved_prefixes.get(obj_key)
        if entries:
            for pref, pref_ok in entries:
                for r in rlist:
                    ok = pref_ok and r["path_resolved"]
                    full_path = join_url_paths(pref, r["path"]) if ok else r["path"]
                    reason = "" if ok else "Express router prefix could not be statically resolved"
                    sig = (r["method"], full_path, f"{fpath}:{r['line']}")
                    if sig not in seen:
                        seen.add(sig)
                        features.append(_make_feature(r["method"], full_path, f"{fpath}:{r['line']}", "express", prefix_resolved=ok, unresolved_reason=reason))
        elif obj_key in routers or var != "app":
            for r in rlist:
                sig = (r["method"], r["path"], f"{fpath}:{r['line']}")
                if sig not in seen:
                    seen.add(sig)
                    features.append(
                        _make_feature(
                            r["method"],
                            r["path"],
                            f"{fpath}:{r['line']}",
                            "express",
                            prefix_resolved=False,
                            unresolved_reason=f"Express router '{var}' mount prefix not found in repository",
                        )
                    )
        else:
            for r in rlist:
                sig = (r["method"], r["path"], f"{fpath}:{r['line']}")
                if sig not in seen:
                    seen.add(sig)
                    features.append(_make_feature(r["method"], r["path"], f"{fpath}:{r['line']}", "express", prefix_resolved=r["path_resolved"]))
    return features


# ---------------- Next.js / Spring Boot / PHP (Laravel) ----------------

_SPRING_CLASS_MAP_RE = re.compile(r"""@RequestMapping\(\s*(?:(?:value|path)\s*=\s*)?["']([^"']+)["']""")
_SPRING_METHOD_MAP_RE = re.compile(r"""@(Get|Post|Put|Delete|Patch|Request)Mapping\(\s*(?:(?:value|path)\s*=\s*)?["']([^"']*)["']""")
_PHP_PREFIX_GROUP_RE = re.compile(
    r"""Route::prefix\(\s*['"]([^'"]+)['"]\s*\)\s*->\s*group\(\s*function\s*\(\)\s*\{([\s\S]*?)\}\s*\)"""
)
_PHP_ROUTE_RE = re.compile(r"""Route::(get|post|put|delete|patch)\(\s*['"]([^'"]+)['"]""")


def _detect_other_framework_routes(files: dict[str, str]) -> list[dict[str, Any]]:
    features: list[dict[str, Any]] = []
    for fpath, text in files.items():
        norm = fpath.replace("\\", "/")
        # Next.js App Router API routes & pages
        if re.search(r"(?:^|/)app/(.+)/route\.(?:ts|tsx|js|jsx)$", norm):
            m = re.search(r"(?:^|/)app/(.+)/route\.(?:ts|tsx|js|jsx)$", norm)
            assert m is not None
            # Strip route groups like (marketing)
            raw_seg = re.sub(r"\([^)]+\)/?", "", m.group(1)).strip("/")
            route_path = "/" + re.sub(r"\[(?:\.\.\.)?([^\]]+)\]", r"{\1}", raw_seg)
            for hm in re.finditer(r"export\s+(?:async\s+)?function\s+(GET|POST|PUT|DELETE|PATCH)\b", text):
                line_no = text[: hm.start()].count("\n") + 1
                features.append(_make_feature(hm.group(1), route_path, f"{fpath}:{line_no}", "nextjs", prefix_resolved=True))
        elif re.search(r"(?:^|/)pages/(api/.+)\.(?:ts|tsx|js|jsx)$", norm):
            m = re.search(r"(?:^|/)pages/(api/.+)\.(?:ts|tsx|js|jsx)$", norm)
            assert m is not None
            seg = re.sub(r"/index$", "", m.group(1))
            route_path = "/" + re.sub(r"\[(?:\.\.\.)?([^\]]+)\]", r"{\1}", seg)
            features.append(_make_feature("get", route_path, f"{fpath}:1", "nextjs", prefix_resolved=True))
        # Spring Boot controllers (@RequestMapping + @GetMapping / @PostMapping / etc.)
        elif fpath.endswith((".java", ".kt")) and "Mapping(" in text:
            cls_m = _SPRING_CLASS_MAP_RE.search(text)
            cls_prefix = cls_m.group(1) if cls_m else ""
            for mm in _SPRING_METHOD_MAP_RE.finditer(text):
                if cls_m and mm.start() == cls_m.start():
                    continue
                meth = "get" if mm.group(1).lower() == "request" else mm.group(1).lower()
                line_no = text[: mm.start()].count("\n") + 1
                full_path = join_url_paths(cls_prefix, mm.group(2))
                features.append(_make_feature(meth, full_path, f"{fpath}:{line_no}", "spring", prefix_resolved=True))
        # PHP / Laravel Route::prefix(...)->group(...) and top-level Route::get(...)
        elif fpath.endswith(".php") and "Route::" in text:
            covered_spans: list[tuple[int, int]] = []
            for gm in _PHP_PREFIX_GROUP_RE.finditer(text):
                prefix = gm.group(1)
                body = gm.group(2)
                body_offset = gm.start(2)
                covered_spans.append((gm.start(), gm.end()))
                for pm in _PHP_ROUTE_RE.finditer(body):
                    abs_pos = body_offset + pm.start()
                    line_no = text[:abs_pos].count("\n") + 1
                    full_path = join_url_paths(prefix, pm.group(2))
                    features.append(_make_feature(pm.group(1), full_path, f"{fpath}:{line_no}", "php", prefix_resolved=True))
            for pm in _PHP_ROUTE_RE.finditer(text):
                if any(s <= pm.start() <= e for s, e in covered_spans):
                    continue
                line_no = text[: pm.start()].count("\n") + 1
                features.append(_make_feature(pm.group(1), pm.group(2), f"{fpath}:{line_no}", "php", prefix_resolved=True))
    return features


def detect_routes(files: dict[str, str], limit: int = 100) -> list[dict[str, Any]]:
    """Detect routes across FastAPI, Flask, Django, Express, Next.js, Spring, and PHP/Laravel."""
    detected: list[dict[str, Any]] = []
    detected.extend(_detect_python_routes(files))
    detected.extend(_detect_express_routes(files))
    detected.extend(_detect_other_framework_routes(files))
    return detected[:limit]
