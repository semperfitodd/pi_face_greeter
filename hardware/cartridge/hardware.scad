// Stand-ins for the bought parts, used for clearance checks and pictures.

module speaker() { frontal(4.2,puck.z) translate([0,puck_z]) rounded(puck.x,puck.y,15); }
module speaker_marks() {
    frontal(3.6,0.6) translate([0,puck_z]) difference() { circle(22); circle(20.5); }
    frontal(3.6,0.6) for(x=[-48:6:48],z=[-48:6:48])
        if(norm([x,z])>27 && norm([x,z])<62) translate([x,puck_z+z]) circle(1.1,$fn=6);
}
// Right-angle USB-C plug with its flat lead running back, then up.
module speaker_plug() {
    box([-6,19.5,126],[6,28.5,134]);
    box([-4,28,128],[4,50,131.5]);
}
module screen_module() {
    head_frame() {
        frontal(1.6,2.7) translate([0,screen_z]) rounded(screen.x,screen.y,1.3);
        frontal(4.3,4.4) translate([0,screen_z]) rounded(120,77,1);
        mirrored() for(z=[post.y,post.z]) translate([post.x,8.7,screen_z+z]) rotate([-90,0,0]) cylinder(d=5,h=4.9);
    }
}
module screen_face() {
    head_frame() frontal(1.45,0.15) translate([0,screen_z]) {
        for(s=[-1,1]) translate([s*24,-6]) stepped(18,24,1);
        translate([-12,-22]) square([24,4]);
        for(s=[-1,1]) translate([s*13.9-2,-18.1]) square(4);
    }
}
module camera() {
    head_frame() at_lens() {
        difference() {
            translate([-12.5,-9.46,10.25]) cube([25,23.86,1.12]);
            for(x=[-10.5,10.5],y=[-0.1,12.4]) translate([x,y,10]) cylinder(d=2.2,h=2);
        }
        translate([0,0,3.6]) cylinder(d=7.7,h=6.7);
    }
}
module pi_board() { // connector positions from Raspberry Pi's mechanical drawing
    at_pi() {
        board_reference();
        translate([66.5,2.2,7.2]) cube([21.5,16,13.5]);
        for(y=[29.1,47]) translate([70,y-7.5,7.2]) cube([18,15,16]);
        translate([14,17.5,7.2]) cube([38,28,18]);
        translate([6.7,-1.5,7.2]) cube([9,7.4,3.2]);
        for(x=ribbon_sockets) translate([x-1.5,0.7,7.2]) cube([3,15.6,4.1]);
    }
}
module pi_plugs() { // USB-A for the speaker, USB-C for power
    at_pi() {
        translate([88,23.1,8.2]) cube([25,12,14]);
        translate([5.2,-23.5,5.4]) cube([12,22,7]);
    }
}
module ai_board() { at_pi() translate([0,0,26]) cube([65,56,11]); } // an AI HAT+ on a tall header
