# -*- coding: utf-8 -*-
"""Functions to work with the Azure blob store with the data from Minerva."""

# Python imports
import logging
import os
import time
from json import loads

# Django imports
from django.conf import settings

# external imports
# MS Azure imports
from azure.storage.blob import BlobServiceClient
from dateutil.parser import parse

logger = logging.getLogger(__name__)

# Module-level cache for the blob list to avoid repeated network calls during a single task run.
_blob_list_cache: dict | None = None
_blob_list_cache_time: float = 0.0
_BLOB_LIST_CACHE_TTL: float = 60.0  # seconds

# Ensure we lose the http_proxy before accessing web-resources
if "http_proxy" in os.environ:
    del os.environ["http_proxy"]
if "https_proxy" in os.environ:
    del os.environ["https_proxy"]


def get_blob_service_client(sas_url=None):
    """Return a BlobServiceClient using the secret SAS settings."""
    if sas_url is None:
        sas_url = f"{settings.SAS_DATA['URL']}{settings.SAS_DATA['TOKEN']}"

    try:
        return BlobServiceClient(account_url=sas_url)
    except Exception as ex:
        logger.error(f"Unable to open BlobClient - error {ex}")


def get_container_client(container_name=None, blob_service_client=None):
    """Get a Blob container client, use django settings by default."""
    if blob_service_client is None:
        blob_service_client = get_blob_service_client()
    if container_name is None:
        container_name = settings.SAS_DATA["CONTAINER"]
    try:
        return blob_service_client.get_container_client(container_name)
    except Exception as ex:
        logger.error(f"Unable to open ContainerClient - error {ex}")


def get_blob_client(blob_name, container_name=None, blob_service_client=None):
    """Get a Blob container client, use django settings by default."""
    if blob_service_client is None:
        blob_service_client = get_blob_service_client()
    if container_name is None:
        container_name = settings.SAS_DATA["CONTAINER"]
    container_client = get_container_client(container_name=container_name, blob_service_client=blob_service_client)
    blobs = get_blob_list(container_client)
    if blob_name in blobs:
        blob_name = blobs[blob_name]["name"]
    try:
        return blob_service_client.get_blob_client(container=container_name, blob=blob_name)
    except Exception as ex:
        logger.error(f"Unable to open ContainerClient - error {ex}")


def get_blob_list(container_client=None):
    """Build a dictionary of blobs in the store.

    Results are cached for up to ``_BLOB_LIST_CACHE_TTL`` seconds when called with the
    default container client, to avoid repeated network round-trips within a single task run.
    """
    global _blob_list_cache, _blob_list_cache_time
    now = time.monotonic()
    use_cache = container_client is None
    if use_cache and _blob_list_cache is not None and (now - _blob_list_cache_time) < _BLOB_LIST_CACHE_TTL:
        return _blob_list_cache
    if container_client is None:
        container_client = get_container_client()
    blob_list = container_client.list_blobs()
    ret = {}
    for blob in blob_list:
        name_parts = blob.name.split("/")
        if name_parts[-1].endswith(".json") or name_parts[-1].endswith(".DataReady"):
            ret[name_parts[-1]] = blob
    if use_cache:
        _blob_list_cache = ret
        _blob_list_cache_time = now
    return ret


def _parse_blob_dates(record):
    """Decode date strings in Minerva JSON objects using the export's wall time."""
    for key, value in record.items():
        if isinstance(value, str):
            try:
                record[key] = parse(value, ignoretz=True)
            except (ValueError, OverflowError):
                continue
    return record


def get_blob_by_name(name, smart_dates=True, raw=False):
    """Read a blob name and convert it to a json data structure."""
    container_client = get_container_client()
    blobs = get_blob_list()
    object_hook = _parse_blob_dates if smart_dates else None
    return_data = []
    if name in blobs:
        blob = blobs[name]
        try:
            raw_data = container_client.download_blob(blob.name).read()
            if raw:
                return raw_data
            for line in raw_data.split(b"\r\n"):
                if line.strip() == b"" or line.strip().startswith(b"#"):  # blank lines and comments
                    continue
                data = loads(line, object_hook=object_hook)
                if "results" in data:
                    return_data.extend(data["results"])
                else:
                    logger.error("No results key in line of json data!")
        except Exception as ex:
            logger.error(f"Failed to download nlob {blob.name}  -error {ex}")
            return None
        return return_data
    logger.error(f"Blob {name} not in store!")
    return None
