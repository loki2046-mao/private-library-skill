"""Cross-platform advisory locks; file close releases the lock."""
import os
LOCK_EX=2
LOCK_NB=4
LOCK_UN=8
if os.name != 'nt':
    from fcntl import flock, LOCK_EX, LOCK_NB, LOCK_UN
else:
    import msvcrt,time
    def flock(file, flags):
        file.seek(0)
        if flags & LOCK_UN:
            msvcrt.locking(file.fileno(), msvcrt.LK_UNLCK, 1); return
        while True:
            try:
                msvcrt.locking(file.fileno(), msvcrt.LK_NBLCK, 1); return
            except OSError as exc:
                if flags & LOCK_NB: raise BlockingIOError('Library is busy') from exc
                time.sleep(.1)
