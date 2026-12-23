#!/usr/bin/env python3

import logging
import signal
import sys
import threading
import uuid
from contextlib import contextmanager
from time import sleep
import threading

from pathlib import Path
import IceStorm

import Ice
from Ice import identityToString as id2str

from gst_player import GstPlayer

Ice.loadSlice(str(Path(__file__).parent / 'spotifice_v5.ice'))
import Spotifice  # type: ignore # noqa: E402

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("MediaRender")


class MediaRenderI(Spotifice.MediaRender):
    def __init__(self, player):
        self.player = player
        self.provider = None
        self.provider_found = threading.Event()
        self.current_track = None
        self.publisher = None
        self.proxy = None

    def ensure_player_stopped(self):
        if self.player.is_playing():
            raise Spotifice.PlayerError(reason="Already playing")

    def ensure_provider_bound(self):
        if not self.provider:
            raise Spotifice.BadReference(reason="No MediaProvider bound")

    # --- RenderConnectivity ---

    def bind_media_provider(self, media_provider, current=None):
        print("BIND", id(self))
        try:
            proxy = media_provider.ice_timeout(500)
            print("Proxy recibido:", proxy)
            print("Endpoints:", proxy.ice_getEndpoints())
            self.provider = media_provider

        except Ice.ConnectionRefusedException as e:
            raise Spotifice.BadReference(reason=f"MediaProvider not reachable: {e}")

        logger.info(f"Bound to MediaProvider '{id2str(media_provider.ice_getIdentity())}'")

    def unbind_media_provider(self, current=None):
        print("UNBIND", id(self))
        try:
            self.provider = None
            self.provider_found.clear()
            self.stop(current)
            
        except Spotifice.PlayerError as e:
            logger.error(f"Unbinding despite stop failure: {e.reason}")

        print("UNBIND DESPUÉS:", self.provider_found.is_set())
        logger.info("Unbound MediaProvider")

    # --- ContentManager ---

    def load_track(self, track_id, current=None):
        print("LOAD", id(self), self.provider, self.provider_found.is_set())
        try:
            if self.provider is None:
                self.provider_found.clear()
                self.fun_find_track(track_id, current)

                if not self.provider_found.wait(timeout=10):
                    raise Spotifice.BadReference(
                        reason="No MediaProvider found"
                    )

            if self.provider is None:
                raise Spotifice.BadReference(
                    reason="Provider not bound"
                )
        
        finally:
            print("LOAD END:", threading.get_ident())

    def get_current_track(self, current=None):
        return self.current_track     

    # --- PlaybackController ---

    @contextmanager
    def keep_playing_state(self, current):
        playing = self.player.is_playing()
        if playing:
            self.stop(current)
        try:
            yield
        finally:
            if playing:
                self.play(current)

    def play(self, current=None):
        assert current, "remote invocation required"
        print("PLAY", id(self), self.provider, self.provider_found.is_set())

        self.ensure_provider_bound()

        if not self.current_track:
            raise Spotifice.TrackError(reason="No track loaded")

        self.ensure_player_stopped()

        try:
            self.provider.open_stream(current.id, self.current_track.id)
        except Spotifice.BadIdentity as e:
            logger.error(f"Error starting stream: {e.reason}")
            raise Spotifice.StreamError(reason="Strean setup failed")

        self.player.play(self.chunk_reader(current.id))
        if not self.player.confirm_play_starts():
            raise Spotifice.PlayerError(reason="Failed to confirm playback")

    def chunk_reader(self, render_id):
        provider = self.provider

        def read_chunk(chunk_size):
            try:
                return provider.get_chunk(render_id, chunk_size)
            except Spotifice.IOError as e:
                logger.error(f"Playback of track '{e.item}' aborted: {e.reason}")
            except Ice.Exception as e:
                logger.critical(e)

        return read_chunk

    def stop(self, current=None):
        if self.provider and current:
            self.provider.close_stream(current.id)
            self.unbind_media_provider()

        if not self.player.stop():
            raise Spotifice.PlayerError(reason="Failed to confirm stop")

        logger.info("Stopped")

    # MediaFinderListener

    def track_found(self, track_info, provider, current= None):
        print("TRACK_FOUND", id(self), self.provider_found.is_set())
        self.bind_media_provider(provider)
        self.provider_found.set()

        try:
            with self.keep_playing_state(current):
                self.current_track = track_info
                logger.info(f"Current track set to: {self.current_track.title}")

        except Spotifice.TrackError as e:
            logger.error(f"Error setting track: {e.reason}")
            raise

    # find track

    def fun_find_track(self, track_id, current):
        proxy = Spotifice.MediaRenderPrx.uncheckedCast(current.adapter.createProxy(current.id))
        self.publisher.find_track(track_id, proxy)


def shutdown_on_interrupt(ic):
    def shutdown(*_):
        ic.shutdown()

    if threading.current_thread() is threading.main_thread():
        signal.signal(signal.SIGINT,  shutdown)
        signal.signal(signal.SIGTERM, shutdown)

def get_topic_manager(ic):
    key = 'IceStorm.TopicManager.Proxy'
    proxy = ic.propertyToProxy(key)
    if proxy is None:
        raise KeyError(f"property '{key}' not set")

    print("Using IceStorm in: '%s'" % key)
    retval = IceStorm.TopicManagerPrx.checkedCast(proxy)
    if not retval:
        raise ValueError("Invalid proxy for TopicManager")

    return retval

def main(ic, player):
    shutdown_on_interrupt(ic)

    servant = MediaRenderI(player)

    properties = ic.getProperties()
    identity = properties.getPropertyWithDefault(
        'Spotifice.MediaRender.Identity',  str(uuid.uuid1()))

    adapter = ic.createObjectAdapter('Spotifice.MediaRenderAdapter')
    proxy = adapter.add(servant, ic.stringToIdentity(identity))
    servant.proxy = Spotifice.MediaRenderPrx.uncheckedCast(proxy)
    logger.info(f"MediaRender: {proxy}")

    adapter.activate()

    topic_mgr = get_topic_manager(ic)

    topic_name = "Busqueda"
    try:
        topic = topic_mgr.retrieve(topic_name)
    except IceStorm.NoSuchTopic:
        topic = topic_mgr.create(topic_name)

    publisher = Spotifice.MediaFinderPrx.uncheckedCast(topic.getPublisher())

    servant.publisher = publisher

    while not ic.isShutdown():
        sleep(0.5)

    logger.info("Server shutdown.")


if __name__ == "__main__":
    if len(sys.argv) < 2:
        sys.exit("Usage: media_render.py --Ice.Config=<config-file>")

    with Ice.initialize(sys.argv) as communicator, GstPlayer() as player:
        main(communicator, player)
