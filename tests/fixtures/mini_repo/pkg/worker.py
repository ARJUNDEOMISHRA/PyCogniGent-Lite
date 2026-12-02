from .base import Base, normalize as clean


class Worker(Base):
    def update(self, value):
        try:
            self.total = clean(value)
        except ValueError:
            self.reset()

    def reset(self):
        self.total = 0

    def current(self):
        return self.total


def run():
    async def child():
        return 4

    return child()


raise RuntimeError("target repositories must never be imported")
