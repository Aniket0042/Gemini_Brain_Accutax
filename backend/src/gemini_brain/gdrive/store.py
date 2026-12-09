"""
store.py — Google Drive tokens on disk, encrypted, one file per Accutax AI user (files/store.py). Uses the Gmail token
key (gdrive.token_key) and its own folder (gdrive.token_dir).
"""
from __future__ import annotations

from gemini_brain import gdrive
from gemini_brain.files.idmap import IdMap
from gemini_brain.files.store import TokenStore

tokens = TokenStore("gdrive", gdrive.token_key, gdrive.token_dir)
ids = IdMap("gd", tokens.directory)

encrypt = tokens.encrypt
decrypt = tokens.decrypt
save = tokens.save
load = tokens.load
connected = tokens.connected
delete = tokens.delete
