"""Cuadros: bulk import of a Claude theme folder, with metadata."""

from __future__ import annotations

import json
import os
import shutil
from pathlib import Path
from typing import Any

from frame_carousel import CarouselError, load_manifest, select_items

CUADROS_FILE = os.path.join(os.path.dirname(__file__), "cuadros.json")


def empty_store() -> dict[str, Any]:
    return {"artworks": {}, "carousels": {}}


def load_store() -> dict[str, Any]:
    if not os.path.exists(CUADROS_FILE):
        return empty_store()
    with open(CUADROS_FILE, encoding="utf-8") as handle:
        data = json.load(handle)
    data.setdefault("artworks", {})
    data.setdefault("carousels", {})
    return data


def save_store(data: dict[str, Any]) -> None:
    with open(CUADROS_FILE, "w", encoding="utf-8") as handle:
        json.dump(data, handle, indent=2, ensure_ascii=False)
        handle.write("\n")


def collection_name(manifest: dict[str, Any], theme_dir: Path) -> str:
    return str(manifest.get("title") or theme_dir.name).strip()


def artwork_fields(item: dict[str, Any], manifest: dict[str, Any], theme_dir: Path) -> dict[str, str]:
    """Fill title, author, style and series from the manifest and the collection name."""
    name = collection_name(manifest, theme_dir)
    titulo = str(item.get("titulo") or item.get("title") or "").strip()
    autor = str(item.get("autor") or item.get("artist") or item.get("author") or "").strip()
    serie = str(
        item.get("serie")
        or item.get("series")
        or manifest.get("serie")
        or manifest.get("series")
        or name
    ).strip()
    estilo = str(
        item.get("estilo")
        or item.get("style")
        or manifest.get("estilo")
        or manifest.get("style")
        or item.get("group")
        or name
    ).strip()
    if not titulo:
        titulo = Path(str((item.get("files") or {}).get("washi") or "cuadro")).stem
    return {"titulo": titulo, "autor": autor, "estilo": estilo, "serie": serie}


def import_theme(
    theme_dir: str | Path,
    *,
    variant: str = "washi",
    upload_folder: str,
    thumbnail_folder: str,
    make_thumbnail,
) -> dict[str, Any]:
    theme_path = Path(theme_dir).expanduser().resolve()
    manifest = load_manifest(theme_path)
    items = select_items(
        manifest,
        variant=variant,
        group=None,
        all_groups=True,
        extras=False,
    )
    name = collection_name(manifest, theme_path)
    collection_id = str(manifest["id"])
    store = load_store()
    imported = []

    for item in items:
        source = theme_path / item["_rel"]
        if not source.is_file():
            raise CarouselError(f"Falta el archivo {item['_rel']}.")
        filename = f"{collection_id}_{variant}_{int(item.get('order') or 0):02d}{source.suffix.lower()}"
        destination = Path(upload_folder) / filename
        shutil.copy2(source, destination)
        thumb = make_thumbnail(str(destination))
        if thumb:
            thumb_name = Path(filename).stem + "_thumb.jpg"
            Path(thumbnail_folder, thumb_name).write_bytes(thumb)
        fields = artwork_fields(item, manifest, theme_path)
        record = {
            "filename": filename,
            "collection_id": collection_id,
            "collection_name": name,
            "order": int(item.get("order") or 0),
            "variant": variant,
            "source": str(source),
            **fields,
        }
        store["artworks"][filename] = record
        imported.append(record)

    save_store(store)
    return {
        "collection_id": collection_id,
        "collection_name": name,
        "variant": variant,
        "count": len(imported),
        "artworks": imported,
    }


def list_cuadros() -> dict[str, Any]:
    store = load_store()
    artworks = sorted(store["artworks"].values(), key=lambda row: (row.get("serie") or "", row.get("order") or 0))
    collections: dict[str, dict[str, Any]] = {}
    for row in artworks:
        bucket = collections.setdefault(
            row["collection_id"],
            {
                "id": row["collection_id"],
                "name": row.get("collection_name") or row.get("serie"),
                "serie": row.get("serie"),
                "estilo": row.get("estilo"),
                "count": 0,
            },
        )
        bucket["count"] += 1
    return {
        "collections": list(collections.values()),
        "artworks": artworks,
        "carousels": list(store["carousels"].values()),
    }


def convert_collection(collection_id: str) -> dict[str, Any]:
    store = load_store()
    artworks = [
        row for row in store["artworks"].values() if row.get("collection_id") == collection_id
    ]
    if not artworks:
        raise CarouselError(f"No hay cuadros en la colección {collection_id}.")
    artworks.sort(key=lambda row: int(row.get("order") or 0))
    carousel = {
        "id": collection_id,
        "name": artworks[0].get("serie") or collection_id,
        "collection_id": collection_id,
        "variant": artworks[0].get("variant"),
        "items": [
            {
                "filename": row["filename"],
                "order": row.get("order"),
                "titulo": row.get("titulo"),
                "autor": row.get("autor"),
                "estilo": row.get("estilo"),
                "serie": row.get("serie"),
            }
            for row in artworks
        ],
    }
    store["carousels"][collection_id] = carousel
    save_store(store)
    return carousel
