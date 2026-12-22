#!/usr/bin/env python3

import logging
import signal
import sys
import threading
import uuid
from collections import namedtuple
from pathlib import Path
from time import sleep

import json
import hashlib
import secrets

import Ice
from Ice import identityToString as id2str

import metadata
from gst_transcoder import GstTranscoder

Ice.loadSlice(f'-I{Ice.getSliceDir()} spotifice_v3.ice')
import Spotifice  # type: ignore # noqa: E402

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("MediaProvider")

LocalTrack = namedtuple('LocalTrack', 'info path')

USERS_DIR = "/home/rugar/Documentos/Repositorios/Spotifice/spotifice_v3/users"

class User:
    def __init__(self, username, fullname, email, created_at, salt, digest):
        self.username = username
        self.fullname = fullname
        self.email = email
        self.created_at = created_at
        self.salt = salt
        self.digest = digest

    def get_user_info(self):
        return Spotifice.UserInfo(
            username=self.username,
            fullname=self.fullname,
            email=self.email,
            created_at=self.created_at
        )

class StreamedFile:
    def __init__(self, track_info, filepath):
        self.track = track_info

        try:
            self.transcoder = GstTranscoder(filepath)
        except Exception as e:
            raise Spotifice.IOError(track_info.id, f"Error opening media file: {e}")

    def read(self, size):
        return self.transcoder.read(size)

    def close(self):
        try:
            self.transcoder.close()
        except Exception as e:
            logger.error(f"Error closing file for track '{self.track.id}': {e}")

    def __repr__(self):
        return f"<StreamState '{self.track.id}'>"

class SecureStreamManagerI(Spotifice.SecureStreamManager):

    def __init__(self, user_name, provider):
        self.user_name = user_name
        self.provider = provider
        self.str_identity = None

    def open_stream(self, track_id, current=None):
        track = self.provider.get_track(track_id)

        if not self.str_identity:
            raise Spotifice.BadIdentity(self.str_identity, "Invalid render identity")

        self.close_stream(current)
        self.provider.active_streams[self.str_identity] = StreamedFile(track.info, track.path)

        logger.info("Open stream for track '{}' on render '{}'".format(
            track.info.title, self.str_identity))

    def close_stream(self, current=None):
        if stream_state := self.provider.active_streams.pop(self.str_identity, None):
            stream_state.close()
            logger.info(f"Closed stream for render '{self.str_identity}'")

    def get_chunk(self, chunk_size, current=None):
        try:
            streamed_file = self.provider.active_streams[self.str_identity]
        except KeyError:
            raise Spotifice.StreamError(self.str_identity, "No open stream for render")

        try:
            data = streamed_file.read(chunk_size)
            if not data:
                logger.info(f"Track exhausted: '{streamed_file.track.title}'")
                self.close_stream(self.str_identity, current)
            return data

        except Exception as e:
            raise Spotifice.IOError(
                streamed_file.track.id, f"Error reading file: {e}")

class MediaProviderI(Spotifice.MediaProvider):
    def __init__(self, media_dir, adapter, ic):
        self.adapter = adapter
        self.media_dir = Path(media_dir)
        self.users_dir = USERS_DIR
        self.tracks = {}  # track_id -> LocalTrack
        self.users = {}
        self.user = {}
        self.active_streams = {}  # securestreammanager -> StreamedFile
        self.load_media()
        self.load_users()
        self.print_users()
        self.ic = ic


    def print_users(self):
        for user in self.users.keys():
            print(user)

    def get_track(self, track_id):
        try:
            return self.tracks[track_id]
        except KeyError:
            raise Spotifice.TrackError(track_id, "Track not found")

    def load_media(self):
        for filepath in sorted(Path(self.media_dir).iterdir()):
            if not filepath.is_file() or filepath.suffix.lower() != ".mp3":
                continue

            try:
                info = self.track_info(filepath)
            except metadata.UnreadableFile as e:
                logger.warning(f"Skipping '{filepath.name}': {e}")
                continue

            self.tracks[info.id] = LocalTrack(info, filepath)

        logger.info(f"Load media:  {len(self.tracks)} tracks")

    def load_users(self):
        for filepath in sorted(Path(USERS_DIR).iterdir()):
            if not filepath.is_file() or filepath.suffix.lower() != ".json":
                print("no")
                continue 
            self.users_data(filepath)

        logger.info(f"Load users:  {len(self.users)} users")

    @staticmethod
    def track_info(filepath):
        return Spotifice.TrackInfo(
            id=metadata.identify(filepath),
            title=metadata.title(filepath))
    
    @staticmethod
    def user_info(user_name, datos):
        return Spotifice.UserInfo(
            username = user_name,
            fullname = datos["fullname"].strip(),
            email = datos["email"].strip(),
            created_at = datos["created_at"]
        )

    def users_data(self, filepath):
        with open(filepath, "r", encoding="utf-8") as archivo:
            datos = json.load(archivo)
            print(datos)
        for user_name, usuario in datos.items():
            self.users[user_name] = User(
            username=user_name,
            fullname=usuario["fullname"].strip(),
            email=usuario["email"].strip(),
            created_at=usuario["created_at"],
            salt=usuario["salt"],
            digest=usuario["digest"]
        )

    def print_users(self):
        for user in self.users:
            print(user)

    # ---- MusicLibrary ----
    def get_all_tracks(self, current=None):
        return [each.info for each in self.tracks.values()]

    def get_track_info(self, track_id, current=None):
        return self.get_track(track_id).info

    # Session

    def save_user(self, user_name):
        self.user = self.users[user_name]

    def get_user_info(self, current=None):
        return self.user_info(self.user)

    def authenticate(self, media_render, user_name, password, current=None):
        if self.verify_password(password, self.users[user_name].salt, self.users[user_name].digest):
            secure_stream_manager = SecureStreamManagerI(user_name, self)
            proxy = self.adapter.addWithUUID(secure_stream_manager)
            secure_stream_manager.str_identity = id2str(proxy.ice_getIdentity())
            return Spotifice.SecureStreamManagerPrx.checkedCast(proxy)
        else:
            raise Spotifice.AuthError(password, "Invalid password")

    # Authenticate

    def verify_password (self, password : str , salt : str , digest : str ) -> bool :
        calc = hashlib.md5(( password + salt ).encode('utf - 8')).hexdigest()
        return secrets.compare_digest( calc , digest )

def shutdown_on_interrupt(ic):
    def shutdown(*_):
        ic.shutdown()

    if threading.current_thread() is threading.main_thread():
        signal.signal(signal.SIGINT,  shutdown)
        signal.signal(signal.SIGTERM, shutdown)


def main(ic):
    shutdown_on_interrupt(ic)

    properties = ic.getProperties()
    identity = properties.getPropertyWithDefault(
        'Spotifice.MediaProvider.Identity',  str(uuid.uuid1()))
    media_dir = properties.getPropertyWithDefault(
        'Spotifice.MediaProvider.Content', 'media')
    adapter = ic.createObjectAdapter("Spotifice.MediaProviderAdapter")
    servant = MediaProviderI(Path(media_dir), adapter, ic)

    proxy = adapter.add(servant, ic.stringToIdentity(identity))
    logger.info(f"MediaProvider: {proxy}")

    adapter.activate()

    while not ic.isShutdown():
        sleep(0.5)

    logger.info("Server shutdown")


if __name__ == "__main__":
    if len(sys.argv) < 2:
        sys.exit("Usage: media_provider.py --Ice.Config=<config-file>")

    with Ice.initialize(sys.argv) as communicator:
        main(communicator)
