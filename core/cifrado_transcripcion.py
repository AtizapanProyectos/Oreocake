"""Cifrado del texto de grabaciones, compatible con los expedientes existentes."""
import os
from functools import lru_cache

from cryptography.fernet import Fernet, MultiFernet
from django.db import models

PREFIX = 'hope:fernet:v1:'


@lru_cache(maxsize=4)
def _keyring(config):
    keys = [Fernet(key.strip().encode('ascii')) for key in config.split(',') if key.strip()]
    return MultiFernet(keys) if keys else None


def transcript_keyring():
    return _keyring(os.environ.get('HOPE_TRANSCRIPT_KEYS', ''))


class TranscriptTextField(models.TextField):
    """Same SQL storage as TextField; the envelope is an application concern."""

    def deconstruct(self):
        name, _, args, kwargs = super().deconstruct()
        return name, 'django.db.models.TextField', args, kwargs

    def from_db_value(self, value, expression, connection):
        if not value or not value.startswith(PREFIX):
            return value
        keyring = transcript_keyring()
        if not keyring:
            raise ValueError('Falta la clave de cifrado de transcripciones.')
        return keyring.decrypt(value[len(PREFIX):].encode('ascii')).decode('utf8')

    def get_db_prep_save(self, value, connection):
        value = super().get_db_prep_save(value, connection)
        if isinstance(value, str) and value and (keyring := transcript_keyring()):
            return PREFIX + keyring.encrypt(value.encode('utf8')).decode('ascii')
        return value
