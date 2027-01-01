# Radtel RM-08 Microphone Dropped Key Fix

The RM-08's hand microphone loses some of its key presses, roughly 7 in every 100. The cause is a small bug in the microphone's own firmware, not in the radio, so a radio firmware update can't cure it.

Radtel have assured me their engineers are looking into this, so the safest and easiest option is to wait for their solution. However, there is no way to predict how long that will take. For those who don't want to wait, this is how to fix the microphone yourself.

**Please read this first:** you will be opening the microphone and changing its firmware, which you do at your own risk. It may affect your warranty. I have done this successfully on two of my microphones (well I only have two), and after the fix no key presses were lost.

## What you will need

- A Radtel RM-08 radio and microphone
- A small cross head screwdriver
- A Torx Security T8 screwdriver
- A thin flat bladed screwdriver or pry tool
- A computer with a free USB port. I used a Windows PC.
- A CMSIS-DAP (DAPLink) USB probe with SWD support, around £10 on sites like eBay or Amazon
  - The one I used was this: https://www.amazon.co.uk/dp/B0HH9751ZX
  - But any probe with the same specs should work.
- Three wires, and a way to connect them to the circuit board (see below)
- The two files in this repository: **fix_mic.py** and **read_mic.py**

## Opening the microphone

1. Unplug the microphone from the radio.
2. Remove the four cross head screws on the back. Two are visible. The other two are underneath the Radtel label at the base, so you will need to peel the label off.
3. Unclip the back plate. It is clipped on tightly. I couldn't shift it with a plastic spudger and had to lever it up with a thin flat bladed screwdriver. Take care, as it is easy to scuff the plastic.
4. Remove the five recessed Torx Security T8 screws underneath.
5. Lift off the back panel. Go gently, as the buttons, button pads and top LED lens may fall out. Keep them somewhere safe for reassembly.

## Connecting the probe

You can now see the back of the microphone's circuit board. Note the four pads:

![PCB Guide Image](guide.jpg)

| Pad | Connect to |
|---|---|
| DIO (top pad) | DIO / SWDIO on the probe |
| Ground | GND on the probe |
| CLK | CLK / SWCLK on the probe |
| 3.3V (bottom pad) | **Nothing. Leave it unconnected.** |

The microphone gets its power from the radio, so don't connect the probe's 3.3V or 5V pins to anything.

How you connect to the pads is up to you. You can solder wires to them, or use a pogo pin header or a connection clamp. The connection must stay solid throughout, and no wire should touch a neighbouring pad.
- If you are buying a pogo pin connector or clamp, get a single row, 4 pin one with 1.27 mm pitch. Leave the pin that lands on the 3.3V pad unconnected.
- When using a clamp, you will need to remove the PCB fixing screws in order to lift the board out for the clamp to attach to the PCB. Take care doing this as there is a ribbon cable from the PCB to the front panel, you don't want to be pulling on that. Before ordering a clamp, make sure it has enough clearance to reach the pins. The pins on mine were about 10 mm from the edge of the board, but I'd recommend taking your own measurements.

Then, in this order:

1. Make sure the radio is powered off.
2. Plug the probe into your computer.
3. Plug the microphone into the radio.
4. Power the radio on. Leave it on until you have finished, and don't press PTT.

## Preparing the computer

These steps are for Windows you will need to adjust them for other OSes like Linux, and you only need to do them once.

1. Create a new folder, such as C:\mic, and save **fix_mic.py** and **read_mic.py** into it.
2. Open PowerShell from the Start menu and install Python:

```
winget install Python.Python.3.12
```

3. Close PowerShell and open it again, otherwise the next command won't be found.
4. Install pyOCD, the software that talks to the probe:

```
py -m pip install pyocd
```

5. Go to your folder:

```
cd C:\mic
```

## Checking the connection

This command only reads the microphone. It doesn't change anything:

```
py fix_mic.py status
```

You should see:

```
The microphone has the ORIGINAL firmware.
```

If you see anything else, don't go any further until you have looked at "If something goes wrong" below.

## Applying the fix

1. Run:

```
py fix_mic.py fix
```

2. The tool saves a backup of your microphone's firmware in the same folder, with a name starting **mic-before-**. Keep this file.
3. When asked, type **WRITE** in capitals and press Enter.
4. Don't touch the wires, the radio or the computer until you see:

```
Done. All 64 KB checked: the microphone has the FIXED firmware.
```

The tool changes just two bytes. It rewrites only the small 512 byte block that contains them, then checks the microphone's entire firmware.

## Testing and reassembly

1. Unplug the probe from the computer, and the microphone from the radio.
2. Turn the radio off and disconnect your wires from the pads.
3. Refit the buttons, button pads and LED lens, then the back panel with its five Torx screws.
4. Plug the microphone in, power the radio on and try the keys. Every press should now register.
5. Clip the back plate on, refit the four cross head screws and replace the label.

## If something goes wrong

- **"No CMSIS-DAP probe found on USB"**: the computer can't see the probe. Try another USB port or cable, and check that your probe is a CMSIS-DAP type.
- **Another message starting "Stopped" when you run status**: check that the radio is on and the microphone is plugged in, then check your three connections. DIO and CLK being swapped is an easy mistake to make.
- **"Two reads of the flash differ"**: the connection is poor. Improve it, or try a slower speed by adding --khz 100 to the end of the command.
- **"A firmware this tool doesn't know"**: your microphone has a different firmware version. The tool won't write to it, so please stop there and let me know in the comments.
- **The fix fails part way through**: leave everything connected and powered, and run the same fix command again. The microphone may not work until this succeeds.

## Going back to the original firmware

Connect everything as before and run:

```
py fix_mic.py restore
```

If you try this, let me know in the comments how you get on.
