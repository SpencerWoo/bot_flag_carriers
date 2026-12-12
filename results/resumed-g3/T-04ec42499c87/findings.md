# Diagnose G3 flag races and test an earlier intervention

I predict that opening a lane through friendly pieces will save racing turns before RING. In the 25 nonwins, G3 still held its flag at the finish 18 times, reached RING only five times, and declined only 24 of 168 available open advances. The diagnosis did not count friendly jams separately. The concrete mechanism is in G3’s clearance loop. It requires the mover to start on its selected route and finish off it, so it cannot deliberately move an off-route ally to make room for a trapped blocker. My change works backward from a safe, friendly-occupied forward square to find a legal move that starts clearing it in at most three moves. It favors lanes with a further open advance and takes the planned square once clear. On paired seeds, I predict more carrier advances within four own turns of the first qualifying jam, more first arrivals at RING, and more flag wins against G3.

50 challenger wins and 29 Master wins in 96 games. Three-player edge 33.3 pp, four-player 10.4 pp. This was a development screen using paired seat swaps.

The frozen candidate advanced to independent qualification. [Tested policy](20436f37e1938c826a0d09ac571b57b86fc910e83edd8586dc0567cf14b39920.mjs) · [Development results](development.json)

In a separate 48-game G3 self-play sample, the focal seat lost 25 games. Its original Marshal survived in 16 losses. Across those 25 losses, G3 passed up a certain early interception on 0 turns. [Fresh diagnosis and per-game results](race-diagnosis.json)
