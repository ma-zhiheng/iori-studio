"""An original twelve-bar miniature for testing the whole editor offline."""
def seaside():
    # (pitch, length in eighths). A small rising pickup, then the motif in thirds.
    melody = []
    chords = []
    phrase = [
        [(76,3),(74,1),(72,2),(67,2)], [(69,2),(72,1),(74,1),(76,4)],
        [(77,2),(76,2),(72,3),(69,1)], [(71,3),(72,1),(74,4)],
        [(79,3),(76,1),(74,2),(72,2)], [(69,2),(72,2),(76,1),(79,1),(81,2)],
        [(79,2),(76,1),(74,1),(72,2),(69,2)], [(74,3),(71,1),(67,4)],
        [(76,3),(74,1),(72,2),(67,2)], [(69,2),(72,2),(77,2),(76,2)],
        [(74,2),(72,1),(69,1),(71,3),(67,1)], [(72,8)],
    ]
    for bar,(phrase_bar,root) in enumerate(zip(phrase,[0,9,5,7,0,9,5,7,0,5,7,0])):
        t = bar * 4
        chords.append(dict(t=t, root=root, minor=root==9))
        for p,n in phrase_bar:
            melody.append(dict(t=t,p=p,v=86 if t%4==0 else 76,d=n/2))
            t += n/2
    return dict(melody=melody, chords=chords, beats=48, offset=0, bpm=84)
