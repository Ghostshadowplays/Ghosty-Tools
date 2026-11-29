import os
import logging

logger = logging.getLogger(__name__)

class FileShredder:
    @staticmethod
    def shred(file_path, passes=3):
        """Request a tracked logical overwrite; physical erasure is not guaranteed."""
        if not os.path.isfile(file_path):
            return False, "File not found."
        
        if type(passes) is not int or not 1 <= passes <= 7:
            return False, "Choose between one and seven overwrite passes."
        from src.core.recovery.integration import removal_operation, run_operations
        return run_operations("Overwrite and delete selected file; no content backup", [
            removal_operation(file_path, overwrite_passes=passes)])
