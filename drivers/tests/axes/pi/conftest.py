import sys
from collections.abc import Generator
from unittest.mock import Mock, patch

import pytest


@pytest.fixture
def gcs() -> Generator[Mock]:
    device = Mock(axes=["A"], connected=True)
    device.qIDN.return_value = "PI-E816 V3.25"
    device.read.return_value = "111150532"
    device.CloseConnection.side_effect = lambda: setattr(device, "connected", False)
    with patch.dict(sys.modules, pipython=Mock(GCSDevice=Mock(return_value=device))):
        yield device
