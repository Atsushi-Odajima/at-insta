import pytest

from inscript.private_access import LOCAL_URL, PRIVATE_PORT, PrivateAccessError, private_url
from inscript.web import create_app


def test_show_only_private_https_route_to_this_app():
    hostname = 'pc.example.ts.net'
    endpoint = f'{hostname}:{PRIVATE_PORT}'
    config = {
        'TCP': {str(PRIVATE_PORT): {'HTTPS': True}},
        'Web': {endpoint: {'Handlers': {'/': {'Proxy': LOCAL_URL}}}},
    }
    assert private_url({}, hostname) is None
    assert private_url(config, hostname) == f'https://{endpoint}/'
    config['AllowFunnel'] = {endpoint: True}
    with pytest.raises(PrivateAccessError, match='公開設定'):
        private_url(config, hostname)
    config.pop('AllowFunnel')
    config['Web'][endpoint]['Handlers']['/']['Proxy'] = 'http://127.0.0.1:9999'
    with pytest.raises(PrivateAccessError, match='別の設定'):
        private_url(config, hostname)


def test_both_local_and_https_paths_can_reach_login(tmp_path):
    app = create_app(tmp_path, testing=True)
    client = app.test_client()
    assert client.get('/health').data == b'In Script'
    assert client.get('/').location == '/login'
    assert '; Secure' not in client.get('/login').headers['Set-Cookie']
    https_client = app.test_client()
    assert '; Secure' in https_client.get('/login', base_url='https://pc.example.ts.net:8443').headers['Set-Cookie']
    assert https_client.get('/api/state', base_url='https://pc.example.ts.net:8443').status_code == 401
