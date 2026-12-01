"""
Installation verification script for MultiGrab.
Run this to check if all dependencies are properly installed.
"""
import sys
import importlib
from typing import Tuple, List


def check_python_version() -> Tuple[bool, str]:
    """Check if Python version is 3.8 or higher."""
    version = sys.version_info
    if version.major >= 3 and version.minor >= 8:
        return True, f"✓ Python {version.major}.{version.minor}.{version.micro}"
    else:
        return False, f"✗ Python {version.major}.{version.minor}.{version.micro} (requires 3.8+)"


def check_module(module_name: str, display_name: str = None) -> Tuple[bool, str]:
    """Check if a Python module is installed."""
    if display_name is None:
        display_name = module_name
    
    try:
        mod = importlib.import_module(module_name)
        version = getattr(mod, '__version__', 'unknown version')
        return True, f"✓ {display_name} ({version})"
    except ImportError:
        return False, f"✗ {display_name} (not installed)"


def check_ffmpeg() -> Tuple[bool, str]:
    """Check if FFmpeg is installed."""
    import shutil
    ffmpeg_path = shutil.which('ffmpeg')
    
    if ffmpeg_path:
        return True, f"✓ FFmpeg (found at {ffmpeg_path})"
    else:
        return False, "✗ FFmpeg (not found in PATH)"


def check_project_files() -> List[Tuple[bool, str]]:
    """Check if all project files exist."""
    from pathlib import Path
    
    required_files = [
        'main.py',
        'gui.py',
        'downloader.py',
        'models.py',
        'config.py',
        'utils.py',
        'requirements.txt',
        'README.md'
    ]
    
    results = []
    for filename in required_files:
        exists = Path(filename).exists()
        status = "✓" if exists else "✗"
        results.append((exists, f"{status} {filename}"))
    
    return results


def main():
    """Run all installation checks."""
    print("=" * 60)
    print("MultiGrab Installation Check")
    print("=" * 60)
    print()
    
    all_passed = True
    
    # Check Python version
    print("1. Python Version")
    passed, msg = check_python_version()
    print(f"   {msg}")
    if not passed:
        all_passed = False
    print()
    
    # Check required modules
    print("2. Required Python Packages")
    modules = [
        ('yt_dlp', 'yt-dlp'),
        ('customtkinter', 'customtkinter'),
        ('PIL', 'Pillow'),
        ('requests', 'requests'),
    ]
    
    for module_name, display_name in modules:
        passed, msg = check_module(module_name, display_name)
        print(f"   {msg}")
        if not passed:
            all_passed = False
    print()
    
    # Check FFmpeg
    print("3. FFmpeg")
    passed, msg = check_ffmpeg()
    print(f"   {msg}")
    if not passed:
        print("   ⚠ Warning: FFmpeg is required for merging video+audio streams")
        print("   See README.md for installation instructions")
    print()
    
    # Check project files
    print("4. Project Files")
    file_results = check_project_files()
    for passed, msg in file_results:
        print(f"   {msg}")
        if not passed:
            all_passed = False
    print()
    
    # Final result
    print("=" * 60)
    if all_passed:
        print("✓ All checks passed! You're ready to run MultiGrab.")
        print()
        print("To start the application, run:")
        print("   python main.py")
    else:
        print("✗ Some checks failed. Please install missing dependencies.")
        print()
        print("To install Python packages, run:")
        print("   pip install -r requirements.txt")
        print()
        print("See README.md for detailed installation instructions.")
    print("=" * 60)
    
    return 0 if all_passed else 1


if __name__ == "__main__":
    sys.exit(main())
