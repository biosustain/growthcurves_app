"""Stand-in for numba, which cannot run in the browser: functions are not compiled.

pyod (ECOD outlier removal) imports numba only to speed up its functions.
"""


def njit(function=None, **options):
    if function is None:
        return lambda f: f
    return function


jit = njit
prange = range
