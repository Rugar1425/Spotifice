#!/usr/bin/env -S python3 -u

import sys
import Ice
from pathlib import Path

Ice.loadSlice(str(Path(__file__).parent / 'exercise.ice'))
import Example


def main(ic):
    proxy = ic.stringToProxy("MaxMinService -t -e 1.1:tcp -h 187.33.145.67 -p 4000 -t 60000")
    exercise = Example.CounterPrx.checkedCast(proxy)

    if not exercise:
        raise RuntimeError('Invalid proxy')

    exercise.registerStudent("05721146", "Rubén García")
    exercise.sendMaxMin("05721146", 0, 0)
    


if __name__ == "__main__":
    with Ice.initialize(sys.argv) as communicator:
        main(communicator)