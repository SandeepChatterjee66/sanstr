#!/usr/bin/env python3
"""
Setup script for sanstr - A powerful string manipulation tool
"""

from setuptools import setup, find_packages
from pathlib import Path

# Read the README file
this_directory = Path(__file__).parent
long_description = (this_directory / "README.md").read_text(encoding='utf-8')

setup(
    name="sanstr",
    version="1.0.0",
    author="Sandeep Chatterjee",
    author_email="sandeepchatterjee123321@gmail.com",
    description="A powerful string manipulation language and utility",
    long_description=long_description,
    long_description_content_type="text/markdown",
    url="https://github.com/SandeepChatterjee66/sanstr",
    packages=find_packages(),
    classifiers=[
        "Development Status :: 5 - Production/Stable",
        "Intended Audience :: Developers",
        "Intended Audience :: System Administrators",
        "License :: OSI Approved :: MIT License",
        "Operating System :: OS Independent",
        "Programming Language :: Python :: 3",
        "Programming Language :: Python :: 3.8",
        "Programming Language :: Python :: 3.9",
        "Programming Language :: Python :: 3.10",
        "Programming Language :: Python :: 3.11",
        "Programming Language :: Python :: 3.12",
        "Topic :: Software Development :: Libraries :: Python Modules",
        "Topic :: Text Processing",
        "Topic :: Utilities",
    ],
    python_requires=">=3.8",
    entry_points={
        "console_scripts": [
            "sanstr=sanstr:main",
        ],
    },
    install_requires=[
        # Standard library only - no external dependencies
    ],
    extras_require={
        "dev": [
            "pytest>=6.0",
            "pytest-cov",
            "black",
            "flake8",
            "mypy",
        ],
    },
    include_package_data=True,
    zip_safe=False,
    keywords=[
        "string manipulation",
        "templating",
        "text processing",
        "file operations",
        "command line tool",
        "cli",
        "automation",
    ],
    project_urls={
        "Bug Reports": "https://github.com/SandeepChatterjee66/sanstr/issues",
        "Source": "https://github.com/SandeepChatterjee66/sanstr",
        "Documentation": "https://github.com/SandeepChatterjee66/sanstr/blob/main/README.md",
    },
)