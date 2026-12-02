class Base:
    pass


def normalize(value):
    if value < 0:
        raise ValueError("negative")
    return value
