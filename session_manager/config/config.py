import os
import os.path

from dotenv import load_dotenv

from config.logger import logger

curPath = os.path.dirname(__file__)

env = os.path.join(curPath, "../env/dev.env")
if os.path.exists(env):
    load_dotenv(env)


class EnvConfig:
    _env_prefix = 'ENV_'
    _secrets = {}

    def __init__(self):
        env_dist = os.environ
        for param in env_dist:
            if param.startswith(self._env_prefix):
                self.set_value(param, env_dist[param])

    def guard_v(self, key, value):
        if hasattr(self, key) and type(getattr(self, key)) is bool:
            if value.lower() in ['true', '1']:
                return True
            if value.lower() in ['false', '0']:
                return False
            return ''
        else:
            return value

    def set_value(self, key, value):
        value_checked = self.guard_v(key, value)
        if hasattr(self, key) and value_checked != '':
            setattr(self, key, value_checked)
            # logger.info(f'{type(self).__name__}: {key},{self.hide_value(key, value)}')
        else:
            logger.info(f'{type(self).__name__} invalid: {key},{value}')

    def hide_value(self, key, value):
        if key in self._secrets:
            return value[0] + '*******' + value[len(value) - 1]
        else:
            return value


class DBConfig(EnvConfig):
    """db config"""
    _env_prefix = "SQL_"
    _secrets = {'SQL_PASSWORD': 1}
    SQL_TYPE = 'postgresql'
    SQL_ASYNC_DRIVER = "asyncpg"
    SQL_HOST = 'docker.for.mac.host.internal'
    SQL_PORT = '5432'
    SQL_USER = 'postgres'
    SQL_PASSWORD = 'postgres'
    SQL_DB_NAME = 'computer_use_container_manager'
    SQL_DEFAULT_DB = 'postgres'
    db_url = ''
    db_url_async = ''
    base_url = ''

    def __init__(self):
        super().__init__()
        self.db_url = '%s://%s:%s@%s:%s/%s' % (
            self.SQL_TYPE, self.SQL_USER, self.SQL_PASSWORD, self.SQL_HOST, self.SQL_PORT, self.SQL_DB_NAME)
        self.base_url = '%s://%s:%s@%s:%s/%s' % (
            self.SQL_TYPE, self.SQL_USER, self.SQL_PASSWORD, self.SQL_HOST, self.SQL_PORT, self.SQL_DEFAULT_DB)
        
        scheme_async = f"{self.SQL_TYPE}+{self.SQL_ASYNC_DRIVER}"
        self.db_url_async = '%s://%s:%s@%s:%s/%s' % (
            scheme_async,
            self.SQL_USER,
            self.SQL_PASSWORD,
            self.SQL_HOST,
            self.SQL_PORT,
            self.SQL_DB_NAME
        )

db_config = DBConfig()

