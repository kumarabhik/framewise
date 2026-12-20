"""Track 2 recommender: 10 fit-checked frames per shopper from face scan, Rx and history.

Self-contained: loads the organiser's Track 2 `public/` folder, never the hidden labels.
Every list is filtered to the shopper's fit window (frame_width_mm within
fit_frame_width_min_mm..max_mm) before it is returned; lists are never padded with unfit frames.
"""
