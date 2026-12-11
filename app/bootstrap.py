from pathlib import Path

from .discovery import seed_sources
from .profile import Preferences, Profile

def initialize(store):
    if not store.get('profile'):
        profile=Profile()
        store.set('profile',profile.model_dump())
    if not store.get('preferences'): store.set('preferences',Preferences().model_dump())
    seed_sources(store)
