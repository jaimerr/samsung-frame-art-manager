#!/usr/bin/env python3
"""Bulk carousel uploader for Samsung The Frame.

Reads a theme folder with carousel.json and uploads one variant to the TV
in a single command, over one connection.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

SCHEMA = "frame-carousel/1"
EXPECTED_SIZE = (2160, 3840)
DEFAULT_LIBRARY = Path.home() / "Documents/Familia MRR/Rivendell/Frame"
STATE_DIR = Path(os.environ.get("FRAME_CAROUSEL_HOME", Path.home() / ".frame-carousel"))
MY_PICTURES = "MY-C0002"


class CarouselError(Exception):
    pass


def state_path() -> Path:
    return STATE_DIR / "state.json"


def token_path() -> Path:
    return STATE_DIR / "token.txt"


def load_state() -> dict[str, Any]:
    path = state_path()
    if not path.exists():
        return {"carousels": {}}
    return json.loads(path.read_text(encoding="utf-8"))


def save_state(state: dict[str, Any]) -> None:
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    tmp = state_path().with_suffix(".tmp")
    tmp.write_text(json.dumps(state, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    tmp.replace(state_path())


def jpeg_size(path: Path) -> tuple[int, int]:
    data = path.read_bytes()
    if data[:2] != b"\xff\xd8":
        raise CarouselError(f"{path.name} no es un JPEG.")
    i = 2
    while i < len(data) - 8:
        if data[i] != 0xFF:
            i += 1
            continue
        marker = data[i + 1]
        if marker in {0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF}:
            height = int.from_bytes(data[i + 5 : i + 7], "big")
            width = int.from_bytes(data[i + 7 : i + 9], "big")
            return width, height
        if marker in {0xD8, 0xD9} or 0xD0 <= marker <= 0xD7:
            i += 2
            continue
        length = int.from_bytes(data[i + 2 : i + 4], "big")
        i += 2 + length
    raise CarouselError(f"No pude leer el tamaño de {path.name}.")


def file_hash(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def load_manifest(theme_dir: Path) -> dict[str, Any]:
    manifest_path = theme_dir / "carousel.json"
    if not manifest_path.exists():
        raise CarouselError(f"No está {manifest_path}. Hay que leer carousel.json, no el CSV.")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if manifest.get("schema") != SCHEMA:
        raise CarouselError(f"El schema tiene que ser {SCHEMA}.")
    if not manifest.get("id") or not isinstance(manifest.get("items"), list):
        raise CarouselError("carousel.json necesita id e items.")
    return manifest


def select_items(
    manifest: dict[str, Any],
    *,
    variant: str,
    group: str | None,
    all_groups: bool,
    extras: bool,
) -> list[dict[str, Any]]:
    selected = []
    for item in manifest["items"]:
        item_group = str(item.get("group") or "")
        files = item.get("files") or {}
        is_extra = item_group == "extras" or bool(item.get("extra"))
        if is_extra and not extras:
            continue
        if group and not all_groups and item_group != group:
            continue
        file_key = variant
        if is_extra and variant not in files and f"diptych-{variant}" in files:
            file_key = f"diptych-{variant}"
        if file_key not in files:
            raise CarouselError(f"El item {item.get('order')} no tiene la variante {variant}.")
        chosen = dict(item)
        chosen["_file_key"] = file_key
        chosen["_rel"] = files[file_key]
        selected.append(chosen)
    selected.sort(key=lambda item: int(item.get("order") or 0))
    if not selected:
        raise CarouselError("Ningún item coincide con la variante y el grupo pedidos.")
    return selected


def plan_upload(theme_dir: Path, items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    planned = []
    for item in items:
        path = (theme_dir / item["_rel"]).resolve()
        if not path.is_file():
            raise CarouselError(f"Falta el archivo {item['_rel']}.")
        width, height = jpeg_size(path)
        if (width, height) != EXPECTED_SIZE:
            raise CarouselError(
                f"{path.name} mide {width}x{height}. Tiene que ser 2160x3840, sin recortar."
            )
        planned.append(
            {
                "order": item.get("order"),
                "title": item.get("title"),
                "group": item.get("group") or "",
                "file": item["_rel"],
                "path": str(path),
                "bytes": path.stat().st_size,
                "sha256": file_hash(path),
            }
        )
    return planned


def print_plan(carousel_id: str, variant: str, planned: list[dict[str, Any]]) -> None:
    total = sum(item["bytes"] for item in planned)
    print(f"{carousel_id} · {variant} · {len(planned)} archivos · {total / (1024 * 1024):.1f} MB")
    for item in planned:
        print(f"  {int(item['order']):02d}  {item['file']}  {item['bytes']} bytes")


class SamsungArtClient:
    """One persistent samsungtvws art connection."""

    def __init__(self, tv_ip: str, timeout: int = 60):
        self.tv_ip = tv_ip
        self.timeout = timeout
        self.tv = None
        self.art = None

    def connect(self) -> None:
        try:
            from samsungtvws import SamsungTVWS
        except ImportError as exc:
            raise CarouselError(
                "Falta samsungtvws. Instálalo con: pip install 'samsungtvws[async,encrypted]'"
            ) from exc
        STATE_DIR.mkdir(parents=True, exist_ok=True)
        self.tv = SamsungTVWS(
            host=self.tv_ip,
            port=8002,
            token_file=str(token_path()),
            timeout=self.timeout,
            name="FrameCarousel",
        )
        self.tv.open()
        self.art = self.tv.art()

    def close(self) -> None:
        if self.tv is not None:
            try:
                self.tv.close()
            except Exception:
                pass

    def upload(self, data: bytes) -> str:
        assert self.art is not None
        try:
            return self.art.upload(data, file_type="JPEG", matte="none", portrait_matte="none")
        except TypeError:
            return self.art.upload(data, file_type="JPEG", matte="none")

    def delete_list(self, content_ids: list[str]) -> None:
        if not content_ids:
            return
        assert self.art is not None
        if hasattr(self.art, "delete_list"):
            self.art.delete_list(content_ids)
            return
        for content_id in content_ids:
            self.art.delete(content_id)

    def select_image(self, content_id: str) -> None:
        assert self.art is not None
        self.art.select_image(content_id, show=True)

    def start_slideshow(self, interval_minutes: int, shuffle: bool) -> str:
        assert self.art is not None
        kwargs = {
            "duration": interval_minutes,
            "type": shuffle,
            "category_id": MY_PICTURES,
        }
        if hasattr(self.art, "set_slideshow_status"):
            self.art.set_slideshow_status(**kwargs)
            return "set_slideshow_status"
        if hasattr(self.art, "set_auto_rotation_status"):
            self.art.set_auto_rotation_status(**kwargs)
            return "set_auto_rotation_status"
        raise CarouselError("Esta TV no expone el slideshow de Art Mode.")


def upload_with_retry(client: Any, data: bytes, retries: int = 3) -> str:
    delay = 1.0
    last_error: Exception | None = None
    for attempt in range(1, retries + 1):
        try:
            content_id = client.upload(data)
            if not content_id:
                raise CarouselError("La TV no devolvió content_id.")
            return str(content_id)
        except Exception as exc:  # noqa: BLE001
            last_error = exc
            if attempt == retries:
                break
            time.sleep(delay)
            delay *= 2
    raise CarouselError(f"La subida falló tras {retries} intentos: {last_error}")


def wake_tv(mac: str) -> None:
    try:
        from wakeonlan import send_magic_packet
    except ImportError as exc:
        raise CarouselError("Falta wakeonlan para --wol.") from exc
    send_magic_packet(mac)
    time.sleep(3)


def carousel_record(state: dict[str, Any], carousel_id: str) -> dict[str, Any]:
    return state.setdefault("carousels", {}).setdefault(carousel_id, {"variants": {}})


def previous_ids(record: dict[str, Any], variant: str | None = None) -> list[str]:
    ids: list[str] = []
    variants = record.get("variants") or {}
    chosen = [variant] if variant else list(variants)
    for name in chosen:
        for item in (variants.get(name) or {}).get("items") or []:
            content_id = item.get("content_id")
            if content_id:
                ids.append(content_id)
    return ids


def run_upload(
    theme_dir: Path,
    *,
    tv: str | None,
    variant: str | None,
    group: str | None,
    all_groups: bool,
    extras: bool,
    interval: int | None,
    shuffle: bool | None,
    replace: bool,
    dry_run: bool,
    wol: str | None,
    client_factory: Callable[[str], Any] | None = None,
    pause: float = 0.4,
) -> dict[str, Any]:
    theme_dir = theme_dir.expanduser().resolve()
    manifest = load_manifest(theme_dir)
    display = manifest.get("display") or {}
    variant = variant or display.get("default_variant") or "washi"
    interval = interval if interval is not None else int(display.get("interval_minutes") or 15)
    shuffle = display.get("shuffle", False) if shuffle is None else shuffle
    items = select_items(manifest, variant=variant, group=group, all_groups=all_groups, extras=extras)
    planned = plan_upload(theme_dir, items)
    print_plan(manifest["id"], variant, planned)
    if dry_run:
        return {"dry_run": True, "id": manifest["id"], "variant": variant, "count": len(planned)}

    if not tv:
        raise CarouselError("Hace falta --tv con la IP de la tele.")
    if wol:
        wake_tv(wol)

    state = load_state()
    record = carousel_record(state, manifest["id"])
    variant_state = (record.get("variants") or {}).get(variant) or {"items": []}
    known = {item["file"]: item for item in variant_state.get("items") or []}

    client = client_factory(tv) if client_factory else SamsungArtClient(tv)
    client.connect()
    uploaded = []
    try:
        if replace:
            old_ids = previous_ids(record)
            if old_ids:
                print(f"Borro {len(old_ids)} imágenes de la subida anterior.")
                client.delete_list(old_ids)
            record["variants"] = {}
            known = {}

        for index, item in enumerate(planned, start=1):
            previous = known.get(item["file"])
            if previous and previous.get("sha256") == item["sha256"] and previous.get("content_id"):
                print(f"[{index}/{len(planned)}] ya estaba {item['file']}")
                uploaded.append(previous)
                continue
            print(f"[{index}/{len(planned)}] subo {item['file']}")
            content_id = upload_with_retry(client, Path(item["path"]).read_bytes())
            saved = {
                "file": item["file"],
                "sha256": item["sha256"],
                "content_id": content_id,
                "title": item["title"],
                "order": item["order"],
            }
            uploaded.append(saved)
            record.setdefault("variants", {})[variant] = {
                "items": uploaded,
                "updated_at": datetime.now().isoformat(timespec="seconds"),
            }
            record["title"] = manifest.get("title")
            record["active_variant"] = variant
            record["theme_dir"] = str(theme_dir)
            save_state(state)
            if pause and index < len(planned):
                time.sleep(pause)

        record.setdefault("variants", {})[variant] = {
            "items": uploaded,
            "updated_at": datetime.now().isoformat(timespec="seconds"),
        }
        record["title"] = manifest.get("title")
        record["active_variant"] = variant
        record["interval_minutes"] = interval
        record["shuffle"] = bool(shuffle)
        record["theme_dir"] = str(theme_dir)
        save_state(state)

        method = client.start_slideshow(interval, bool(shuffle))
        client.select_image(uploaded[0]["content_id"])
        print(f"Slideshow {method}: {interval} min, shuffle={bool(shuffle)}. Primera: {uploaded[0]['content_id']}")
    finally:
        client.close()
    return {"id": manifest["id"], "variant": variant, "count": len(uploaded), "items": uploaded}


def cmd_list() -> None:
    state = load_state()
    carousels = state.get("carousels") or {}
    if not carousels:
        print("No hay carruseles subidos.")
        return
    for carousel_id, record in carousels.items():
        active = record.get("active_variant")
        variants = record.get("variants") or {}
        counts = ", ".join(f"{name}:{len((info or {}).get('items') or [])}" for name, info in variants.items())
        print(f"{carousel_id}  activo={active or '-'}  {counts}  {record.get('title') or ''}")


def cmd_remove(carousel_id: str, tv: str, client_factory: Callable[[str], Any] | None = None) -> None:
    state = load_state()
    record = (state.get("carousels") or {}).get(carousel_id)
    if not record:
        raise CarouselError(f"No hay estado para {carousel_id}.")
    ids = previous_ids(record)
    client = client_factory(tv) if client_factory else SamsungArtClient(tv)
    client.connect()
    try:
        client.delete_list(ids)
    finally:
        client.close()
    del state["carousels"][carousel_id]
    save_state(state)
    print(f"Quité {len(ids)} imágenes de {carousel_id}.")


def cmd_switch(
    carousel_id: str,
    variant: str,
    tv: str,
    *,
    client_factory: Callable[[str], Any] | None = None,
) -> None:
    state = load_state()
    record = (state.get("carousels") or {}).get(carousel_id)
    if not record or not record.get("theme_dir"):
        raise CarouselError(f"No sé de qué carpeta salió {carousel_id}. Súbelo primero.")
    previous = record.get("active_variant")
    run_upload(
        Path(record["theme_dir"]),
        tv=tv,
        variant=variant,
        group=None,
        all_groups=True,
        extras=False,
        interval=record.get("interval_minutes"),
        shuffle=record.get("shuffle"),
        replace=False,
        dry_run=False,
        wol=None,
        client_factory=client_factory,
    )
    if previous and previous != variant:
        state = load_state()
        record = state["carousels"][carousel_id]
        old_ids = previous_ids(record, previous)
        client = client_factory(tv) if client_factory else SamsungArtClient(tv)
        client.connect()
        try:
            client.delete_list(old_ids)
        finally:
            client.close()
        record.get("variants", {}).pop(previous, None)
        record["active_variant"] = variant
        save_state(state)
        print(f"Cambiado a {variant}. Quité la variante {previous}.")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Sube colecciones de Frame como carrusel.")
    sub = parser.add_subparsers(dest="command", required=True)

    upload = sub.add_parser("upload", help="Sube una carpeta de tema")
    upload.add_argument("theme_dir")
    upload.add_argument("--tv")
    upload.add_argument("--variant", choices=["washi", "sumi"])
    upload.add_argument("--group")
    upload.add_argument("--all-groups", action="store_true")
    upload.add_argument("--extras", action="store_true")
    upload.add_argument("--interval", type=int)
    upload.add_argument("--shuffle", action="store_true")
    upload.add_argument("--replace", action="store_true")
    upload.add_argument("--dry-run", action="store_true")
    upload.add_argument("--wol")

    listing = sub.add_parser("list", help="Carruseles subidos")
    listing.add_argument("--tv")

    remove = sub.add_parser("remove", help="Quita un carrusel de la TV")
    remove.add_argument("carousel_id")
    remove.add_argument("--tv", required=True)

    switch = sub.add_parser("switch", help="Cambia washi/sumi")
    switch.add_argument("carousel_id")
    switch.add_argument("--variant", required=True, choices=["washi", "sumi"])
    switch.add_argument("--tv", required=True)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        if args.command == "upload":
            run_upload(
                Path(args.theme_dir),
                tv=args.tv,
                variant=args.variant,
                group=args.group,
                all_groups=args.all_groups,
                extras=args.extras,
                interval=args.interval,
                shuffle=True if args.shuffle else None,
                replace=args.replace,
                dry_run=args.dry_run,
                wol=args.wol,
            )
        elif args.command == "list":
            cmd_list()
        elif args.command == "remove":
            cmd_remove(args.carousel_id, args.tv)
        elif args.command == "switch":
            cmd_switch(args.carousel_id, args.variant, args.tv)
    except CarouselError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
