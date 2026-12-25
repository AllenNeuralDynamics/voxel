"""Folder layouts: the run folder is 1 folder of an acquisition's values, with its start time."""

import pytest
from vxl_app.hub.folder_layouts import NewFolderLayout


def test_a_run_folder_names_1_folder_from_the_acquisition_values_with_its_start_time() -> None:
    for text, match in [
        ("{__instrument__}/{__start_time__}", "more than 1 folder"),
        ("{subject_id}_{__start_time__}", "not values of an acquisition"),
        ("{__instrument__}", "needs {__start_time__}"),
    ]:
        with pytest.raises(ValueError, match=match):
            NewFolderLayout(name="Lab", run_folder=text)
