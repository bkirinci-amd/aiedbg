import pytest
from pathlib import Path
from aiedbg.callstack.coordinate_mapper import CoordinateMapper


def test_coordinate_mapper_finds_release_dir():
    mapper = CoordinateMapper("testkernel", aierow_offset=3)
    release_dir = mapper.get_release_directory(1, 2)

    expected = Path("testkernel/Work/aie/1_2/Release")
    assert release_dir == expected


def test_coordinate_mapper_maps_logical_to_physical():
    mapper = CoordinateMapper("testkernel", aierow_offset=3)
    physical_coords = mapper.logical_to_physical(1, 2)

    # 1_2 directory represents col1, row2
    # With aierow_offset=3, physical row = 2 + 3 = 5
    assert physical_coords == (1, 5)


def test_coordinate_mapper_finds_txt_file():
    # Create mock directory structure
    test_dir = Path("/tmp/testkernel")
    release_dir = test_dir / "Work/aie/1_2/Release"
    release_dir.mkdir(parents=True, exist_ok=True)

    txt_file = release_dir / "1_2.txt"
    txt_file.write_text("mock content")

    try:
        mapper = CoordinateMapper(str(test_dir), aierow_offset=3)
        found_txt = mapper.get_txt_file_path(1, 2)

        assert found_txt == txt_file
    finally:
        # Cleanup
        import shutil
        shutil.rmtree(test_dir, ignore_errors=True)