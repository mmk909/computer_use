import logging

logger = logging.getLogger('container-manager')
handler = logging.StreamHandler()
handler.setFormatter(
    logging.Formatter(
        "[%(asctime)s] [%(process)d:%(thread)d] [%(levelname)s] [%(filename)s:%(lineno)d:%(funcName)s] %(message)s",
        "%Y-%m-%d %H:%M:%S %z"))
logger.addHandler(handler)
logger.setLevel(logging.DEBUG)
