const STEPS = [
  ['Legs, arms and ears', ['legs', 'arms', 'hands', 'ears'], 'Slide a hand onto each arm. Then slide the legs and arms into the body, and the ears into the head, from the back until they stop.'],
  ['Screen and camera', ['screen_module', 'screen_face', 'camera', 'camera_keeper', 'screen_cartridge', 'screen_ribbon', 'camera_ribbon'], 'Seat the display, then the camera and its keeper, with a ribbon already in each. Lead the ribbons out of the back, then slide the screen cartridge in.'],
  ['Pi', ['pi_cartridge', 'pi_board', 'pi_keeper', 'pi_plugs', 'speaker_cable_head', 'power_cable_head'], 'Fit the Pi to its cartridge, plug in the speaker cable, and slide it in. The ribbon sockets face you, so plug in both ribbons and the power lead with the head open.'],
  ['Neck and head back', ['neck', 'head_back', 'antenna'], 'Slide the neck into the head, close the back, and drop the antenna down through both. That locks the head.'],
  ['Head onto body', ['power_cable_body'], 'Slide the whole head into the shoulders from behind. Both cords drop in through the open back, so nothing has to be threaded.'],
  ['Speaker', ['speaker', 'speaker_marks', 'speaker_plug', 'speaker_cable_body'], 'Plug the angled end into the EMEET and slide it in.'],
  ['Close the door', ['body_door', 'door_letters', 'slide_bolts'], 'Lay the power lead in the bottom notch and push the door on. Its plugs block every track, and its pegs hold the lead. Move the two gray sliders outward to lock it.'],
];

const CABLE_ROWS = [
  ['Screen to Pi (orange)', '96 mm', '160 mm', 'Out of the side of the screen and around the end of the Pi. No folds.'],
  ['Camera to Pi (red)', '88 mm', '200 mm', 'Down from the camera, over the top of the Pi, one fold into its socket.'],
  ['Speaker to Pi (blue)', '157 mm', '305 mm', 'From the Pi, down through the neck, into the top of the EMEET.'],
  ['Power to Pi (purple)', '352 mm', '1200 mm', 'In at the bottom of the door, up behind the EMEET, through the neck, over the Pi. Length assumes the official Pi supply.'],
];

const CHOICES = [
  ['The Pi lives in the head', 'Both ribbons stay in there with it, and you can take the head off without touching them.'],
  ['The Pi hangs upside down', 'That puts its ribbon sockets level with the one on the screen and gives the power plug room to bend. The software does not care which way up it is.'],
  ['A deep head on medium legs', 'A 90 mm head reads as an old computer monitor, not a tablet. The legs are 36 mm.'],
  ['The head prints without supports', 'The front and back of the head are separate parts, and each prints flat.'],
  ['One pixel size', 'Every outside step is a multiple of 6 mm, and FREYJA is printed into the chest in black pixel letters.'],
  ['The tested parts are kept', 'The screen recess, camera seat and keeper, Pi tray and 0.20 mm slide fit are the same shapes that worked for you.'],
];

const IDEAS = [
  ['Different arms', 'They slide out, so she can wave, hold a sign or put her hands on her hips.'],
  ['A new tilt', 'Only the neck changes, which is a one-hour print.'],
  ['The AI board', 'There is clear space behind the Pi for the AI HAT+ in your plan.'],
  ['A moving head', 'A motorized neck could use the same tracks.'],
];

const PARTS = [
  ['Fit test plate, print this first', 'Gray PLA', '2 h 45 min', '79 g', 'Nine small pieces that try every new sliding and locking joint'],
  ['Head shell and screen surround', 'White + black PETG', '5 h 17 min', '166 g', 'Face down, black for the first 0.8 mm'],
  ['Body with FREYJA lettering', 'White + black PETG', '5 h 5 min', '174 g', 'Chest down'],
  ['Legs', 'Black PETG', '3 h 43 min', '143 g', 'Standing up'],
  ['Head back', 'Black PETG', '2 h 51 min', '83 g', 'Vents down'],
  ['Body door', 'Black + white PETG', '2 h 23 min', '68 g', 'Outside down'],
  ['Neck', 'Black PETG', '1 h', '22 g', 'Front down'],
  ['Screen and Pi cartridges', 'Black PETG', '1 h 48 min', '32 g', 'Flat'],
  ['Hands, antenna, camera and Pi keepers', 'Black PETG', '1 h 15 min', '22 g', 'Flat'],
  ['Arms, ears and door sliders', 'Gray PLA', '1 h 43 min', '46 g', 'Flat'],
];

const OPEN = [
  ['The real fit', 'The computer checks say every part fits, slides in and locks. Only plastic can prove how tight the joints are, so the fit test comes before the long prints.'],
  ['Which side the ribbon contacts face', 'I read the screen socket position from your photo, to within about 3 mm. If a ribbon arrives with its contacts facing the wrong way, it needs one extra fold. Both have over 60 mm to spare.'],
  ['Heat', 'The Pi reached 85 °C in an earlier stress test, and now it sits in a closed head with vents. Run a stress test with the back on before leaving her on all day.'],
  ['The power plug', 'I allowed 22 mm for the stiff part of the plug, plus a 16 mm bend. Check yours against that.'],
];
