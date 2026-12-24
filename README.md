# Vaquum on GitHub

The public page of [Vaquum](https://github.com/Vaquum), and the programs that compute its figures.

- [profile/README.md](profile/README.md) is the page.
- [source/figures.py](source/figures.py) draws every figure for light and dark grounds. It checks what each figure claims and stops if a claim is false.
- [source/data.py](source/data.py) cuts the recorded data the figures are drawn from. It takes only public files, and each is pinned by its SHA-256.

```sh
uv run source/figures.py
```

`figures.py` needs [uv](https://docs.astral.sh/uv/), which fetches fontTools to turn the type into outlines. `data.py` needs Python 3 and nothing else, and only runs when the data changes.

The look and the motion follow [vaquum.fi](https://vaquum.fi). The fonts are Archivo and IBM Plex Mono, under the SIL Open Font License.
