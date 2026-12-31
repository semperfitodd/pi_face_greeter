// Corners cut out of the real parts, to try every joint before the long prints.
// The body corner is her right side, which has the tighter neck track.

module body_corner() { intersection() { children(); box([-80,46,bolt_z-11],[-24,body_d+5,body_h+px]); } }
module head_corner() { head_frame() intersection() { translate([0,-head_y,0]) children(); box([24,42,-1],[80,head_d,42]); } }

module fit_body() { body_corner() torso(); }
module fit_door() { body_corner() body_door(); }
module fit_head() { head_corner() head_shell(); }
module fit_back() { head_corner() head_back(); }
module fit_neck() { intersection() { neck(); box([-60,0,-20],[-23,60,60]); } }
module fit_pin() { head_frame() intersection() { translate([0,-head_y,0]) antenna(); box([0,0,0],[60,head_d,45]); } }
