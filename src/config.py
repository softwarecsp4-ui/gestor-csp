"""Configuración de la app: credenciales de Supabase y modo demo.

Orden de búsqueda de cada valor:
  1. Variable de entorno (ej. SUPABASE_URL)
  2. Archivo .env en la raíz del proyecto (CLAVE=valor)
  3. .streamlit/secrets.toml, con claves planas (SUPABASE_URL = "...")
     o con la sección antigua [supabase] url / anon_key / service_role_key

La service role key solo se usa en el servidor (login por RUT y, más
adelante, Gestión de usuarios). Nunca se envía al navegador.
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import streamlit as st

ROOT = Path(__file__).resolve().parents[1]

_LEGACY = {  # clave plana → clave dentro de [supabase]
    'SUPABASE_URL': 'url',
    'SUPABASE_ANON_KEY': 'anon_key',
    'SUPABASE_SERVICE_ROLE_KEY': 'service_role_key',
}


@lru_cache(maxsize=1)
def _dotenv() -> dict[str, str]:
    path = ROOT / '.env'
    values: dict[str, str] = {}
    if path.exists():
        for line in path.read_text(encoding='utf-8').splitlines():
            line = line.strip()
            if not line or line.startswith('#') or '=' not in line:
                continue
            key, value = line.split('=', 1)
            values[key.strip()] = value.strip().strip('"').strip("'")
    return values


def _secret(name: str) -> str | None:
    try:
        if name in st.secrets:
            return str(st.secrets[name])
        legacy = _LEGACY.get(name)
        if legacy and 'supabase' in st.secrets and legacy in st.secrets['supabase']:
            return str(st.secrets['supabase'][legacy])
    except Exception:  # sin secrets.toml
        return None
    return None


def get(name: str) -> str | None:
    value = os.environ.get(name) or _dotenv().get(name) or _secret(name)
    return value.strip() if value else None


@dataclass(frozen=True)
class SupabaseConfig:
    url: str
    anon_key: str
    service_role_key: str | None


def supabase() -> SupabaseConfig | None:
    url, anon = get('SUPABASE_URL'), get('SUPABASE_ANON_KEY')
    if not url or not anon:
        return None
    return SupabaseConfig(url.rstrip('/'), anon, get('SUPABASE_SERVICE_ROLE_KEY'))

