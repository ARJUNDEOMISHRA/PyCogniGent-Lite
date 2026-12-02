from pathlib import Path

import streamlit as st

from pycognigent.dashboard import render

render(st, Path(__file__).resolve().parents[1])
