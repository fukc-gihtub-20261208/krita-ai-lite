from __future__ import annotations

import asyncio
from collections.abc import Iterable
from enum import Enum

from PyQt6.QtCore import QObject, pyqtSignal

from .. import eventloop, util
from ..backend.client import (
    Client,
    ClientEvent,
    ClientMessage,
    DeviceInfo,
    MissingResources,
    SharedWorkflow,
)
from ..backend.comfy_client import ComfyClient
from ..backend.network import NetworkError
from ..localization import translate as _
from ..settings import PerformancePreset, Settings, settings
from .properties import ObservableProperties, Property


class ConnectionState(Enum):
    disconnected = 0
    connecting = 1
    connected = 2
    error = 3

    discover_models = 10


class Connection(QObject, ObservableProperties):
    state = Property(ConnectionState.disconnected)
    error = Property("")
    progress = Property((1, 1))

    state_changed = pyqtSignal(ConnectionState)
    error_changed = pyqtSignal(str)
    progress_changed = pyqtSignal(tuple)
    models_changed = pyqtSignal()
    message_received = pyqtSignal(ClientMessage)
    workflow_published = pyqtSignal(str)

    def __init__(self):
        super().__init__()

        self._client: Client | None = None
        self._task: asyncio.Task | None = None
        self._workflows: dict[str, dict] = {}
        self._temporary_disconnect = False
        self.error_kind = ""
        self.missing_resources: MissingResources | None = None

    def __del__(self):
        if self._task is not None:
            self._task.cancel()

    async def _connect(self, client: Client):
        if self.state is ConnectionState.connecting:
            return
        if self.state is ConnectionState.connected:
            await self.disconnect()
        self.error = ""
        self.error_kind = ""
        self.state = ConnectionState.connecting
        try:
            await client.connect()

            self.state = ConnectionState.discover_models
            async for status in client.discover_models(refresh=False):
                self.progress = (status.current, status.total)
            self.missing_resources = client.missing_resources

            apply_performance_preset(settings, client.device_info)

            self._client = client
            if self._task is None:
                self._task = eventloop._loop.create_task(self._handle_messages())
            self.state = ConnectionState.connected
            self.models_changed.emit()
        except NetworkError as e:
            self.error = e.message
            self.error_kind = "network"
            self.state = ConnectionState.error
        except MissingResources as e:
            self.error = _(
                "Connection established, but the server is missing required custom nodes or models."
            )
            self.error_kind = "missing_resources"
            self.missing_resources = e
            self.state = ConnectionState.error
        except Exception as e:
            self.error = util.log_error(e)
            self.error_kind = "unknown"
            self.state = ConnectionState.error

    def create_client(self, settings: Settings) -> Client:
        return ComfyClient(settings.server_url)

    def connect(self, client: Client):
        eventloop.run(self._connect(client))

    async def disconnect(self):  # type: ignore (hides QObject.disconnect)
        if self._task is not None:
            self._task.cancel()
            await self._task
            self._task = None

        self._client = None
        self.error = ""
        self.missing_resources = None
        self.state = ConnectionState.disconnected

    def interrupt(self):
        eventloop.run(self.client.interrupt())

    def cancel(self, job_ids: Iterable[str]):
        eventloop.run(self.client.cancel(job_ids))

    def refresh(self):
        async def _refresh():
            await self.client.refresh()
            self.models_changed.emit()

        if self.state is ConnectionState.connected:
            eventloop.run(_refresh())

    @property
    def client(self):
        assert self.state is ConnectionState.connected and self._client is not None
        return self._client

    @property
    def client_if_connected(self):
        return self._client

    @property
    def workflows(self):
        return self._workflows

    async def _handle_messages(self):
        try:
            client = self._client
            self._temporary_disconnect = False
            assert client is not None

            async with client:
                async for msg in client.listen():
                    try:
                        self._handle_message(msg)
                    except asyncio.CancelledError:
                        break
                    except Exception as e:
                        util.client_logger.exception(e)
                        self.error = _("Error handling server message: ") + str(e)
        except asyncio.CancelledError:
            pass  # shutdown

    def _handle_message(self, msg: ClientMessage):
        match msg:
            case (ClientEvent.error, "", *_):
                self.error = _("Error communicating with server: ") + str(msg.error)
            case (ClientEvent.disconnected, *_):
                self._temporary_disconnect = True
                self.error = _("Disconnected from server, trying to reconnect...")
            case (ClientEvent.connected, *_):
                if self._temporary_disconnect:
                    self._temporary_disconnect = False
                    self.error = ""
            case (ClientEvent.published, *_):
                assert isinstance(msg.result, SharedWorkflow)
                self._workflows[msg.result.publisher] = msg.result.workflow
                self.workflow_published.emit(msg.result.publisher)
            case _:
                self.message_received.emit(msg)


def apply_performance_preset(settings: Settings, device: DeviceInfo):
    if settings.performance_preset is PerformancePreset.auto:
        if device.type == "cpu":
            settings.apply_performance_preset(PerformancePreset.cpu)
        elif device.vram <= 6:
            settings.apply_performance_preset(PerformancePreset.low)
        elif device.vram <= 12:
            settings.apply_performance_preset(PerformancePreset.medium)
        else:
            settings.apply_performance_preset(PerformancePreset.high)
