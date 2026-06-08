from pathlib import Path
from typing import Tuple, Optional


class CoordinateMapper:
    """Maps tile coordinates to Release directory paths and handles coordinate transformations."""

    def __init__(self, work_dir: str, aierow_offset: int = 3):
        self.work_dir = Path(work_dir)
        self.aierow_offset = aierow_offset

    def get_release_directory(self, col: int, row: int) -> Path:
        """Get Release directory path for tile coordinates."""
        return self.work_dir / "Work" / "aie" / f"{col}_{row}" / "Release"

    def logical_to_physical(self, col: int, row: int) -> Tuple[int, int]:
        """Convert logical coordinates to physical tile coordinates.

        Args:
            col: Column from directory name (e.g., 1 from 1_2)
            row: Row from directory name (e.g., 2 from 1_2)

        Returns:
            Physical coordinates where row is adjusted by aierow_offset
        """
        physical_row = row + self.aierow_offset
        return (col, physical_row)

    def get_txt_file_path(self, col: int, row: int) -> Optional[Path]:
        """Find .txt file for specified tile coordinates."""
        release_dir = self.get_release_directory(col, row)

        if not release_dir.exists():
            return None

        # Look for {col}_{row}.txt file
        txt_file = release_dir / f"{col}_{row}.txt"
        if txt_file.exists():
            return txt_file

        # Fallback: look for any .txt file in directory
        txt_files = list(release_dir.glob("*.txt"))
        if txt_files:
            return txt_files[0]

        return None

    def validate_tile_exists(self, col: int, row: int) -> bool:
        """Check if tile directory and artifacts exist."""
        txt_file = self.get_txt_file_path(col, row)
        return txt_file is not None and txt_file.exists()