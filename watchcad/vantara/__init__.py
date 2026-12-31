"""Reference-guided 3-D sculpt package for the Vantara dial scene.

The package keeps the public ``watchcad.vantara_models`` facade intact while
splitting the sculpture subjects into focused builders.  All geometry is real
closed triangle-shell mesh geometry; downloaded reference media never enters
the package or the exported GLB.
"""
