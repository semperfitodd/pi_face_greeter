// Shared dimensions and helpers. X = width (robot's left is +X), Y = rearward, Z = up. Millimeters.
// Every outside step is a multiple of px.

tilt = 10; // [5,10,15] degrees the face looks up; only the neck changes

px = 6;
$fn = 40;
e = 0.02;
slip = 0.20;        // per side; the slide gauge fit that worked best
loose = 0.35;       // second rail of each pair, so spacing error cannot jam it

body_w = 25*px;
body_d = 12*px;
body_h = 24*px;
door = 4;
shell_d = body_d-door;
wall = 3.6;
ink = 0.8;          // depth of the inlaid second color

head_w = 26*px;
head_h = 22*px;
head_d = 90;
tube = 66;
face = 4.8;         // thickness the tested camera mount was built for
head_y = -(head_d-body_d)/2;

puck = [116,116,40];
puck_z = 10+puck.y/2;
belly = 112;
screen = [121.1,77.9];
window = [109.1,65.9];
screen_z = 51;
post = [55.65,32,-35.8]; // brass posts from the screen center, and their tested depth
post_tip = 13.7;
lens_z = 105;

neck_y = [16,50];
neck_h = 16;
neck_x = 37;
hip_x = 24;
arm_z = 106;
bolt_z = 65;
antenna_x = 6*px;
ear_z = 56;
ear_y = 26;          // leaves room beside the screen for its ribbon to turn
rails_z = [34,78];
boot = [-24,114];
leg_h = 36;

module box(a,b) { translate(a) cube(b-a); }
module mirrored() { for(s=[-1,1]) scale([s,1,1]) children(); }
module frontal(y,d) { translate([0,y+d,0]) rotate([90,0,0]) linear_extrude(d) children(); }
module rounded(w,h,r) { offset(r) square([w-2*r,h-2*r],center=true); }

// Parts drawn as seen from behind, with their depth along local Z, turned to stand in the robot.
module from_behind(at) { translate(at) rotate([90,0,180]) children(); }

// Rectangle centered on x with n one-pixel stair steps cut from each corner.
module stepped(w,h,n=2) {
    for(i=[0:n]) translate([-w/2+(n-i)*px,i*px]) square([w-2*(n-i)*px,h-2*i*px]);
}

// Stepped outline that shrinks at 45 degrees along Y, so it prints without supports.
module stepped_taper(y,w,h,z,run,n=2) {
    for(i=[0:n]) hull() for(k=[0,1])
        frontal(y+k*(run-e),e) translate([-w/2+(n-i)*px+k*run,z+i*px+k*run])
            square([w-2*(n-i)*px-2*k*run,h-2*i*px-2*k*run]);
}

module dovetail_shape(c,reach=e) {
    offset(delta=c) polygon([[-4.5,-reach],[4.5,-reach],[4.5,0],[8.5,4],[8.5,5],[-8.5,5],[-8.5,4],[-4.5,0]]);
}
// Slot for a dovetail along Y: narrow at the mouth (z = 0), wide at z = 5.
module slot(y1,y2,c=slip) { frontal(y1,y2-y1) dovetail_shape(c); }
// Sliding half, with a narrowed first millimeter to start easily and hide first-layer squish.
module rail(y1,y2) {
    hull() { frontal(y1,0.1) dovetail_shape(-0.45,0.85); frontal(y1+1,0.1) dovetail_shape(0,0.4); }
    frontal(y1+1,y2-y1-1) dovetail_shape(0,0.4);
}

// 5 x 5 pixel lettering, baseline at 0, centered.
glyphs = [["A",[14,17,31,17,17]],["B",[30,17,30,17,30]],["D",[30,17,17,17,30]],["E",[31,16,30,16,31]],
          ["F",[31,16,30,16,16]],["I",[31,4,4,4,31]],["J",[7,2,2,18,12]],["L",[16,16,16,16,31]],
          ["O",[14,17,17,17,14]],["R",[30,17,30,18,17]],["T",[31,4,4,4,4]],["U",[17,17,17,17,14]],
          ["Y",[17,10,4,4,4]],[" ",[0,0,0,0,0]]];
module pixel_text(s,dot) {
    translate([-(len(s)*6-1)*dot/2,0]) for(i=[0:len(s)-1]) {
        rows = glyphs[search(s[i],glyphs)[0]][1];
        for(r=[0:4],c=[0:4]) if(floor(rows[r]/pow(2,4-c))%2==1)
            translate([(i*6+c)*dot-0.01,(4-r)*dot-0.01]) square(dot+0.02);
    }
}
