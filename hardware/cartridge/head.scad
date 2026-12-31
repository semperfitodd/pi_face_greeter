// Head parts. z = 0 is the underside of the head, y = 0 is shared with the neck.
use <camera_mount.scad>
use <pi_tray.scad>

module head_frame() { translate([0,head_y,0]) children(); }
module head_outline(grow=0) { translate([0,-grow]) stepped(head_w+2*grow,head_h+2*grow,2); }
module at_lens() { from_behind([0,0,lens_z]) children(); }
module at_ears() { mirrored() translate([head_w/2,0,ear_z]) rotate([0,-90,0]) children(); }
module neck_slots(y1,y2,right,left) {
    translate([-neck_x,0,0]) slot(y1,y2,right);
    translate([neck_x,0,0]) slot(y1,y2,left);
}

module head_shell() {
    difference() {
        union() {
            head_frame() {
                difference() {
                    frontal(0,tube) head_outline();
                    frontal(face,tube) translate([0,wall]) stepped(head_w-2*wall,head_h-2*wall,2);
                }
                at_lens() camera_forehead_interface();
                intersection() {
                    frontal(0,tube) head_outline();
                    union() {
                        mirrored() {
                            box([neck_x-12,3,0],[neck_x+12,tube,8.6]);
                            for(z=rails_z) {
                                box([head_w/2-9,3,z-6],[head_w/2,tube,z-2.3]);
                                box([head_w/2-9,3,z+2.3],[head_w/2,tube,z+6]);
                            }
                            hull() {
                                box([head_w/2-8.6,ear_y-2,ear_z-12],[head_w/2,tube,ear_z+12]);
                                box([head_w/2-1,ear_y-10,ear_z-12],[head_w/2,tube,ear_z+12]);
                            }
                        }
                        // Socket for the foot of the antenna.
                        translate([antenna_x,0,0]) box([-7,tube-12,0],[7,tube,11]);
                        translate([antenna_x,0,0]) box([-7,3,0],[7,tube,8.6]);
                    }
                }
            }
        }
        head_frame() {
            frontal(-e,6) translate([0,screen_z]) rounded(window.x,window.y,2.5);
            frontal(1.52,6) translate([0,screen_z]) rounded(screen.x+0.9,screen.y+0.9,1.7);
            at_lens() {
                camera_lens_cutout();
                // Room for the camera's flexing jaws to move, behind an unbroken face.
                mirrored() translate([11.99,-9.93,1.4]) cube([2.97,13.78,face]);
            }
            visor_shape();
            translate([antenna_x,tube-5,0]) box([-3.3,-3.3,5.8],[3.3,3.3,head_h+e]);
            at_ears() slot(ear_y-0.3,tube+e);
        }
        neck_slots(neck_y[0]-0.3,200,slip,loose);
        box([-24,neck_y[0]+4,-e],[24,200,wall+e]);
    }
    head_frame() at_lens() mirrored() intersection() {
        camera_lower_jaw();
        translate([0,-15,1.3]) cube([25,40,16]);
    }
}

module visor_shape() {
    frontal(-e,ink+e) {
        difference() {
            translate([0,px]) stepped(22*px,15*px,2);
            translate([0,screen_z]) rounded(window.x,window.y,2.5);
        }
        difference() {
            translate([0,lens_z-2*px]) stepped(6*px,4*px,1);
            translate([0,lens_z]) circle(d=14.2);
        }
    }
}
module visor() { head_frame() visor_shape(); }

module head_back() {
    head_frame() {
        difference() {
            union() {
                frontal(tube,3) head_outline();
                stepped_taper(tube+2.9,head_w,head_h,0,18);
                frontal(tube+20,4) translate([0,18.05]) stepped(head_w-36.1,head_h-36.1,2);
                mirrored() for(z=rails_z) box([head_w/2-8.4,tube-8,z-2],[head_w/2-3.9,tube+e,z+2]);
            }
            // Hollow, leaving a flat rim that closes against the shell.
            stepped_taper(tube-0.1,head_w-2*wall-6,head_h-2*wall-6,wall+3,18);
            frontal(tube+17,3.9) translate([0,wall+21.05]) stepped(head_w-2*wall-42.1,head_h-2*wall-42.1,2);
            for(i=[0:7]) box([-36,tube+20,42+i*px],[36,head_d+e,45+i*px]);
        }
        translate([antenna_x,tube,0]) difference() { // lugs the antenna drops through
            union() {
                box([-8,-10,11.5],[8,13,17]);
                box([-8,-10,head_h-wall-6],[8,2,head_h-wall-0.5]);
            }
            box([-3.3,-8.3,0],[3.3,-1.7,head_h]);
        }
        intersection() {
            at_ears() slot(tube-7,tube+e,-0.15);
            frontal(tube-7,7+e) head_outline();
        }
    }
    intersection() {
        neck_slots(neck_y[1]+0.5,head_y+tube+e,-0.15,-0.15);
        box([-100,0,0],[100,200,10]);
    }
}

// A flat pixel sprite. Its long foot passes through the shell and both lugs of the head's back.
module antenna() {
    head_frame() translate([antenna_x,tube-8,0]) frontal(0,6) {
        translate([-3,6.1]) square([6,head_h+18]);
        translate([-px,head_h]) square([2*px,px]);
        translate([0,head_h+24]) stepped(4*px,4*px,1);
    }
}
module ear() { // robot's left
    head_frame() {
        translate([head_w/2,0,ear_z]) rotate([0,-90,0]) rail(ear_y,tube-7.5);
        box([head_w/2+0.3,ear_y,ear_z-3*px],[head_w/2+px,ear_y+6*px,ear_z+3*px]);
        box([head_w/2+px-e,ear_y+px,ear_z-2*px],[head_w/2+1.5*px,ear_y+5*px,ear_z+2*px]);
    }
}

module cartridge_tongues(y1,y2) {
    mirrored() for(z=rails_z) box([head_w/2-12,y1,z-2],[head_w/2-3.9,y2,z+2]);
}
module screen_cartridge() { // four pads sit on the display's brass posts
    head_frame() {
        difference() {
            union() {
                box([-61,pi_y-3.3,11.6],[61,pi_y-0.3,88]);
                mirrored() for(z=rails_z) box([60,pi_y-3.3,z-4.5],[head_w/2-9.4,pi_y-0.3,z+4.5]);
            }
            box([-46,pi_y-4,24],[46,pi_y,90]); // open above for the camera ribbon
        }
        cartridge_tongues(18,pi_y-0.3);
        mirrored() for(z=[post.y,post.z]) hull() for(dz=[-3,3])
            translate([post.x,post_tip,screen_z+z+dz]) rotate([-90,0,0]) cylinder(d=9,h=pi_y-1-post_tip);
    }
}

pi_y = 30;
// The corner by the power port and SD card. The Pi hangs upside down, which puts its ribbon
// sockets level with the screen's socket and gives the power lead room to bend.
pi_at = [-61,pi_y,73];
module at_pi() { head_frame() translate(pi_at) rotate([-90,0,0]) children(); }
module pi_cartridge() {
    at_pi() intersection() { tray(); translate([-0.25,-10,-1]) cube([66,90,20]); } // drops the unused mounting ears
    head_frame() {
        for(z=rails_z) box([-head_w/2+9.4,pi_y,z-4.5],[head_w/2-9.4,pi_y+2.8,z+4.5]);
        for(x=[3.5,61.5]) box([pi_at.x+x-3.75,pi_y,rails_z[0]],[pi_at.x+x+3.75,pi_y+2.8,rails_z[1]]);
        cartridge_tongues(pi_y,tube-8.3);
    }
}
module pi_keeper() { at_pi() keeper_installed(); }
module camera_keeper_part() { head_frame() at_lens() camera_keeper(); }
