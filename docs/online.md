# Online play

Two to four computers play one match. Each runs the whole game; they only exchange what the players press.

## Play

The host (whose computer others can reach):

```sh
./restreet play --host            # waits for one other computer on port 47652 (TCP and UDP)
./restreet play --host --computers 3 --players 2   # three computers, two players on this one
```

The others:

```sh
./restreet play --join HOST_ADDRESS        # or HOST_ADDRESS:PORT, [IPv6]:PORT
```

The host's players take the first controller ports, then each computer's players in the order they joined (four at most). Everyone
plays with a copy of the host's save card, so the game starts from the same settings everywhere; your own card is not changed and
progress made online is not kept. Saving and loading states (F5, F8) is off. Graphics settings, texture packs and picture effects can
differ between computers.

**Reaching the host.** The other computers connect to the host's port 47652, TCP and UDP. On a home network that works as it is. Over the
internet, forward that port on the host's router, or put the computers on one virtual network (Tailscale, ZeroTier, WireGuard) and use
the host's address there.

**Delay.** What you press reaches the game a few frames later on every computer, the same for everyone: two frames (33 ms) on a home
network, one frame more for every 17 ms of round trip, eight at most. `--delay N` on the host chooses it. When a computer's presses
are late the game waits for them and says who it waits for; after 15 seconds without an answer the session ends.

**Same game.** Every computer needs the same disc (the PAL SLES-53797) and the same game mods; the host refuses one that differs and says
so. Builds of the engine may differ. Every second the computers compare a digest of the game's memory; if they no longer play the same
match, the game stops on every computer and says from which frame.

## How it works

The game is deterministic: for a given disc, card, clock and pad states at every frame, it does the same on every computer and in
every run (`docs/how-it-works.md`; recordings replay with all checkpoints equal). So the computers agree on those and nothing else.

1. **Meeting** (`tools/restreet_online.py`, TCP). Each joining computer sends the protocol version, a hash of the game program and of the
   layer files the game reads (pictures excluded) and its number of players. The host measures the round trip, chooses the delay,
   and sends everyone the session number, the ports of each computer, the delay, the console clock (`--rtc`) and its card.
2. **Lockstep** (`engine/runtime/src/netplay.cpp`, UDP). At every frame the runtime takes the local players' pads once
   (`latch_pads`); online, it hands them to the session for frame + delay and gets back the pads of all four ports for this frame.
   Clients send their pads to the host; the host puts each frame together when it has every computer's pads and sends it to everyone.
   Every packet repeats what the other side has not confirmed (up to 30 frames), so a lost packet costs only a few milliseconds.
   Packets go every 4 ms; a frame of four pads is 36 bytes.
3. **Checks**. Each computer chains a digest of a slice of memory, the CPU registers and the emulated time every frame (the same as
   recordings); every 60 frames clients send theirs and the host compares.

Rewinding and replaying frames (rollback) would hide the delay but costs 8-11 ms per frame replayed, too slow for the target laptops.

## Tests

- `ninja ps2netplaytest && ./ps2netplaytest` (in the build folder): host and clients in one process on 127.0.0.1, 600 frames with 2, 3 and 4
  computers, one with two players, late, reordered and lost packets (up to 20 %); a different digest stops both; a computer that leaves ends it.
- `python3 -m unittest tests.test_online_meeting`: the meeting with two and three computers, refusals, card and clock.
- In the game (2026-12-04): a host and a client on one machine, headless, played 9400 frames from boot to a paused match, with the
  host's player starting the match and the client's player pausing it. Every one of 12 pictures was the same on both computers and the
  same as a local two-player run with every press moved by the delay; once on a clean network (delay 3), once with 15 % loss, 10–30 ms
  lag and 10–20 ms jitter each way (delay 4, round trip about 55 ms). A local run without the second player differs.

Test settings, for the side that sends: `PS2_NET_TEST_LAG_MS`, `PS2_NET_TEST_JITTER_MS`, `PS2_NET_TEST_LOSS` (percent).

Not tested yet: two real computers, the internet, Windows and macOS.
