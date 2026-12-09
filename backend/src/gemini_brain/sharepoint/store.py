"""
store.py — SharePoint tokens on disk, encrypted, one file per Accutax AI user (files/store.py). Uses the Outlook
token key (sharepoint.token_key) and its own folder (sharepoint.token_dir).
"""
from __future__ import annotations

from gemini_brain import sharepoint
from gemini_brain.files.idmap import IdMap
from gemini_brain.files.store import TokenStore

tokens = TokenStore("sharepoint", sharepoint.token_key, sharepoint.token_dir)
ids = IdMap("sp", tokens.directory)

encrypt = tokens.encrypt
decrypt = tokens.decrypt
save = tokens.save
load = tokens.load
connected = tokens.connected
delete = tokens.delete
