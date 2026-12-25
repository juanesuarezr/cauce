"""Desktop launcher: one process with the web server, the background worker and a small window.

`--sin-ventana` runs without the window and prints the address, for development and automated tests.
"""

import argparse
import os
import queue
import shutil
import signal
import sqlite3
import sys
import threading
import time
import traceback
import webbrowser
from contextlib import closing
from pathlib import Path

if not getattr(sys, "frozen", False):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "server"))
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "cauce.settings")

from cauce.paths import DATA, RESOURCES, ensure_data_dirs  # noqa: E402

DB = DATA / "cauce.sqlite3"
CALL = DATA / "config" / "abrir"
TEMPLATE = RESOURCES / "build" / "plantilla.sqlite3"


class Problem(Exception):
    """Something to tell the person in plain words."""


def take_lock():
    """One process per profile. The system releases the lock even if the program dies."""
    handle = open(DATA / "config" / "instancia.lock", "a+")  # noqa: SIM115 - held for the whole life of the process
    try:
        if os.name == "nt":
            import msvcrt

            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        handle.close()
        return None
    return handle


def copy_database(source: Path, target: Path):
    with closing(sqlite3.connect(source)) as a, closing(sqlite3.connect(target)) as b:
        a.backup(b)
        if b.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            raise Problem("La copia previa a la actualización no quedó completa. Tus datos siguen como estaban.")
    if os.name == "posix":
        target.chmod(0o600)


def prepare():
    """Create or update the database. Before an update there is always a checked copy to go back to."""
    import django

    django.setup()
    from django.core.management import call_command
    from django.db import connection, connections
    from django.db.migrations.executor import MigrationExecutor

    existed = DB.exists() and DB.stat().st_size > 0
    if not DB.exists() and TEMPLATE.exists():
        # Applying every migration takes about half a minute; the package ships the empty result.
        partial = DB.with_suffix(".parcial")
        shutil.copyfile(TEMPLATE, partial)
        partial.replace(DB)
    executor = MigrationExecutor(connection)
    known = set(executor.loader.disk_migrations)
    if newer := [
        m for m in executor.loader.applied_migrations if m not in known and m[0] in executor.loader.migrated_apps
    ]:
        raise Problem(
            "Estos datos los abrió una versión más nueva de Cauce. Instala esa versión para continuar. "
            f"No cambiamos nada. Detalle: {newer[0][0]} {newer[0][1]}."
        )
    if not executor.migration_plan(executor.loader.graph.leaf_nodes()):
        return
    saved = None
    if existed:
        if shutil.disk_usage(DATA).free < DB.stat().st_size * 3 + 50_000_000:
            raise Problem(
                "No hay espacio para actualizar con una copia de respaldo. Libera espacio y abre Cauce otra vez."
            )
        stamp = f"{time.strftime('%Y%m%d-%H%M%S')}-{time.time_ns() % 10**9:09d}"
        saved = DATA / "backups" / f"antes-de-actualizar-{stamp}.sqlite3"
        copy_database(DB, saved)
    try:
        call_command("migrate", verbosity=0, interactive=False)
    except Exception as exc:
        connections.close_all()
        if saved:
            for extra in (DB.with_name(DB.name + "-wal"), DB.with_name(DB.name + "-shm")):
                extra.unlink(missing_ok=True)
            copy_database(saved, DB)
            raise Problem(
                "La actualización no terminó. Recuperamos tus datos como estaban antes. Usa la versión anterior."
            ) from exc
        raise
    for old in sorted((DATA / "backups").glob("antes-de-actualizar-*.sqlite3"))[:-3]:
        old.unlink()


class Engine:
    """The web server and the worker, both inside this process and only on this computer."""

    def __init__(self, port=0):
        from cauce.wsgi import application
        from core import jobs
        from modules.work.api import tick
        from waitress.server import create_server

        self.server = create_server(
            application, host="127.0.0.1", port=port, threads=8, ident=None, max_request_body_size=30 * 1024 * 1024
        )
        self.port = self.server.effective_port
        self.stop = threading.Event()
        self.web = threading.Thread(target=self.serve, daemon=True, name="web")
        self.worker = threading.Thread(target=jobs.worker, args=(self.stop, tick), daemon=True, name="trabajos")
        self.web.start()
        self.worker.start()

    def serve(self):
        try:
            self.server.run()
        except OSError:  # closing the socket is how the loop ends
            if not self.stop.is_set():
                raise

    def address(self, path="/"):
        from core.identity import LaunchSecret

        return f"http://127.0.0.1:{self.port}{path}#inicio={LaunchSecret.new()}"

    def close(self):
        self.stop.set()
        self.worker.join(15)
        self.server.close()


def without_window(port: int):
    prepare()
    engine = Engine(port)
    done = threading.Event()
    signal.signal(signal.SIGTERM, lambda *_: done.set())
    print(engine.address(), flush=True)
    try:
        while not done.wait(0.5):
            if CALL.exists():
                CALL.unlink(missing_ok=True)
                print(engine.address(), flush=True)
    except KeyboardInterrupt:
        pass
    engine.close()


def with_window():
    import tkinter as tk
    from tkinter import messagebox, ttk

    root = tk.Tk()
    root.title("Cauce")
    root.resizable(False, False)
    frame = ttk.Frame(root, padding=24)
    frame.grid()
    ttk.Label(frame, text="Cauce", font=("TkDefaultFont", 20, "bold")).grid(sticky="w")
    status = tk.StringVar(value="Preparando tu espacio")
    ttk.Label(frame, textvariable=status, wraplength=340, justify="left").grid(sticky="w", pady=(4, 12))
    progress = ttk.Progressbar(frame, mode="indeterminate", length=340)
    progress.grid(sticky="ew", pady=(0, 12))
    progress.start(20)
    inbox: queue.Queue = queue.Queue()
    engine: Engine | None = None

    def go(path="/"):
        if engine and not webbrowser.open(engine.address(path)):
            messagebox.showinfo("Cauce", f"Abre esta dirección en tu navegador:\n{engine.address(path)}")

    def diagnose():
        def run():
            from modules.work.diagnostics import collect

            inbox.put(("report", collect()))

        threading.Thread(target=run, daemon=True).start()

    def leave():
        if engine and not messagebox.askokcancel(
            "Salir de Cauce",
            "Los recordatorios y las reglas se detienen hasta que vuelvas a abrir. Tus datos quedan guardados.",
        ):
            return
        status.set("Cerrando")
        root.update_idletasks()
        if engine:
            engine.close()
        root.destroy()

    actions = [
        ("Abrir", go),
        ("Crear copia", lambda: go("/ajustes/copias")),
        ("Diagnosticar", diagnose),
        ("Salir", leave),
    ]
    buttons = []
    for text, command in actions:
        b = ttk.Button(frame, text=text, command=command, underline=0)
        b.grid(sticky="ew", pady=3, ipady=5)
        b.bind("<Return>", lambda e, c=command: c())
        buttons.append(b)
    for b in buttons[:-1]:
        b.state(["disabled"])

    def boot():
        try:
            prepare()
            inbox.put(("ready", Engine()))
        except Problem as exc:
            inbox.put(("problem", str(exc)))
        except Exception:  # noqa: BLE001 - shown to the person and kept in the technical log
            with (DATA / "config" / "cauce.log").open("a") as log:
                traceback.print_exc(file=log)
            inbox.put(
                (
                    "problem",
                    f"Cauce no pudo abrir. Tus datos no cambiaron. El detalle técnico está en {DATA / 'config'}.",
                )
            )

    def poll():
        nonlocal engine
        while not inbox.empty():
            kind, value = inbox.get()
            if kind == "report":
                lines = [f"{'Bien' if c['ok'] else 'Revisar'}: {c['name']}. {c['detail']}" for c in value["checks"]]
                messagebox.showinfo("Diagnóstico", "\n".join([f"Versión {value['version']}", *lines]))
                continue
            progress.stop()
            progress.grid_remove()
            if kind == "problem":
                status.set(value)
                continue
            engine = value
            status.set("Cauce está abierto. Puedes cerrar la pestaña y volver con «Abrir».")
            for b in buttons:
                b.state(["!disabled"])
            buttons[0].focus_set()
            go()
        if CALL.exists() and engine:
            CALL.unlink(missing_ok=True)
            root.deiconify()
            root.lift()
            go()
        root.after(400, poll)

    root.protocol("WM_DELETE_WINDOW", leave)
    threading.Thread(target=boot, daemon=True).start()
    poll()
    root.mainloop()


def main():
    parser = argparse.ArgumentParser(prog="cauce")
    parser.add_argument("--sin-ventana", action="store_true", help="Corre sin ventana y escribe la dirección de acceso")
    parser.add_argument("--puerto", type=int, default=0)
    args = parser.parse_args()
    ensure_data_dirs()
    lock = take_lock()
    if lock is None:
        CALL.touch()  # the running instance opens the browser again
        return
    CALL.unlink(missing_ok=True)
    try:
        without_window(args.puerto) if args.sin_ventana else with_window()
    except Problem as exc:
        sys.exit(str(exc))


if __name__ == "__main__":
    main()
