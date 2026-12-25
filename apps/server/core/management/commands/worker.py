import signal
import threading

from django.core.management.base import BaseCommand

from core.jobs import worker


class Command(BaseCommand):
    help = "Trabajos en segundo plano para el servidor de equipo. En el escritorio los corre el lanzador."

    def handle(self, **options):
        from modules.work.api import tick

        stop = threading.Event()
        for s in (signal.SIGTERM, signal.SIGINT):
            signal.signal(s, lambda *_: stop.set())
        worker(stop, tick)
