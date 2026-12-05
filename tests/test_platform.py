from ai_lite.platform_tools import get_cuda_devices


def test_cuda_devices():
    devices = get_cuda_devices()
    assert len(devices) == 0 or devices[0][0] >= 3
