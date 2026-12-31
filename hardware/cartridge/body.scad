// Torso, door, arms, legs and neck. z = 0 is the hip line.

module body_outline() { stepped(body_w,body_h,2); }

module on_body_rails() { // each child is told which side it is on through $side
    for($side=[-1,1]) {
        translate([$side*neck_x,0,body_h]) mirror([0,0,1]) { $rail = "neck"; children(); }
        translate([$side*hip_x,0,0]) { $rail = "hip"; children(); }
        translate([$side*body_w/2,0,arm_z]) rotate([0,-$side*90,0]) { $rail = "arm"; children(); }
    }
}
rail_start = [["neck",neck_y[0]-0.3],["hip",neck_y[0]-0.3],["arm",13.7]];

module torso() {
    difference() {
        union() {
            difference() {
                frontal(0,shell_d) body_outline();
                frontal(4,shell_d) translate([0,10]) stepped(body_w-2*wall,body_h-10-wall,2);
            }
            intersection() {
                frontal(0,shell_d) body_outline();
                mirrored() {
                    box([neck_x-12,3,body_h-8.6],[neck_x+12,shell_d,body_h]);
                    box([body_w/2-8.6,3,arm_z-12],[body_w/2,shell_d,arm_z+12]);
                    box([puck.x/2+0.6,3,9],[puck.x/2+5,46,34]);
                    hull() { // sloped underneath, so it does not start in midair
                        box([64,shell_d-13,bolt_z-10],[body_w/2,shell_d,bolt_z+10]);
                        box([body_w/2-1,shell_d-24,bolt_z-10],[body_w/2,shell_d,bolt_z+10]);
                    }
                }
            }
        }
        frontal(-e,5) translate([0,puck_z]) rounded(belly,belly,14);
        // Open to the back, so the speaker's cable drops in instead of threading through.
        box([-25,14,body_h-wall-1],[25,shell_d+e,body_h+e]);
        on_body_rails() slot(rail_start[search([$rail],rail_start)[0]][1],shell_d+e,$side<0||$rail=="arm"?slip:loose);
        mirrored() bolt_bar(63,body_w/2-2,shell_d-10.2,shell_d-4,6.3);
        box([-3.2,shell_d-8,-e],[3.2,shell_d+e,10+e]);
        torso_letters();
    }
}
module torso_letters() { frontal(-e,ink+e) translate([0,body_h-15]) pixel_text("FREYJA",1.8); }

module body_door() {
    difference() {
        union() {
            frontal(shell_d,door) body_outline();
            frontal(shell_d,door) translate([-48,body_h-px]) square([96,2*px]);
            // Fills the end of every slot, so nothing can slide back out.
            intersection() {
                on_body_rails() slot(neck_y[1]+0.5,shell_d+e,-0.15);
                box([-100,neck_y[1]+0.5,-10],[100,shell_d+e,200]);
            }
            mirrored() for(z=[30,104]) box([38,45.5,z-4],[46,shell_d+e,z+4]);
            mirrored() bolt_guide();
            cable_posts();
        }
        box([-3.2,shell_d-e,-e],[3.2,body_d-1.4,12]);
        box([-3.2,shell_d-e,-e],[3.2,body_d+e,5.2]);
        for(i=[0:5]) box([-30,shell_d-e,24+i*px],[30,body_d+e,24+i*px+3]);
        mirrored() difference() {
            box([34,shell_d-e,bolt_z-6],[62.2,body_d+e,bolt_z+6]);
            // Bumps the thumb tab clicks past: one holds it locked, one keeps the bolt in the door.
            for(x=[43,53]) translate([x,body_d-2,bolt_z-6.2]) scale([1,1,0.55]) rotate([90,0,0]) cylinder(d=1.4,h=5,center=true);
        }
        door_letters();
    }
}
module door_letters() {
    translate([0,body_d-ink,112]) rotate([90,0,180]) linear_extrude(ink+e) pixel_text("BUILT BY TODD",1.5);
}
module bolt_guide() {
    difference() {
        box([52.6,shell_d-13,bolt_z-9],[62,shell_d+e,bolt_z+9]);
        box([52,shell_d-10,bolt_z-6.3],[63,shell_d-3.8,bolt_z+6.3]);
        box([52,shell_d-4,bolt_z-6],[62.2,shell_d+1,bolt_z+6]);
    }
}
module cable_posts() { // weave the power lead between these so a tug never reaches the Pi
    for(p=[[-6,16],[0.5,30],[-6,44]]) box([p.x,shell_d-9,p.y-2.5],[p.x+5.5,shell_d+e,p.y+2.5]);
}

// Its rear edges slope, so the pocket it locks into has only a narrow ceiling to print over air.
module bolt_bar(x1,x2,y1,y2,half) {
    translate([x1,0,bolt_z]) rotate([90,0,90]) linear_extrude(x2-x1)
        polygon([[y1,-half],[y2-3,-half],[y2,3-half],[y2,half-3],[y2-3,half],[y1,half]]);
}
module slide_bolt() { // robot's left; mirror for the other. Shown locked.
    bolt_bar(46.6,72.4,shell_d-9.8,shell_d-4.2,6);
    difference() {
        box([53.9,shell_d-4.3,bolt_z-5.7],[61.9,body_d+4,bolt_z+5.7]);
        for(i=[0:2]) box([55+i*2.3,body_d+3,bolt_z-7],[56.2+i*2.3,body_d+5,bolt_z+7]);
    }
}

// One piece for each arm. The hand goes on from the body side, so the torso wall then keeps it on.
module arm() {
    x = body_w/2;
    y = neck_y;
    translate([x,0,arm_z]) rotate([0,-90,0]) rail(14,y[1]);
    box([x+0.3,14,arm_z-3*px],[x+2*px,y[1],arm_z+2*px]);
    box([x+px,14,arm_z-8*px],[x+3*px,14+4*px,arm_z+px]);
    hand_joint(0,x+px,x+3*px);
}
module hand_joint(c,x1,x2) {
    translate([x1,14+2*px,arm_z-8*px]) rotate([0,90,0]) linear_extrude(x2-x1)
        offset(delta=c) polygon([[-e,-3.5],[-e,3.5],[3.5,7],[4.5,7],[4.5,-7],[3.5,-7]]);
}
module hand() {
    x = body_w/2;
    difference() {
        box([x+0.5,11,arm_z-12*px],[x+3.5*px,11+5*px,arm_z-8*px-0.2]);
        hand_joint(slip,x+px-0.2,x+4*px);
        box([x,11+1.7*px,arm_z-12*px-e],[x+4*px,11+3.3*px,arm_z-10*px]);
    }
}

// The torso covers the open tops of the ballast wells.
module legs() {
    difference() {
        union() {
            mirrored() {
                translate([hip_x,0,0]) rail(neck_y[0],neck_y[1]);
                box([13,6,-leg_h],[72,body_d-6,0]);
                for(i=[0:2]) box([12,boot[0]+i*px,-leg_h+i*px-(i>0?e:0)],[78-i*3,boot[1]-i*px,-leg_h+(i+1)*px]);
            }
            box([-20,6,-px],[20,body_d-6,0]);
        }
        mirrored() {
            box([36,10,-leg_h+3],[61.5,body_d-10,e]);
            for(x=[24,66],y=[boot[0]+12,boot[1]-12]) translate([x,y,-leg_h-e]) cylinder(d=20.6,h=ink+e);
        }
        box([-3.2,body_d-14,-px-e],[3.2,body_d,e]);
    }
}

// Lower rails sit in the shoulders, upper rails in the head.
module on_tilt() { translate([0,37,neck_h]) rotate([-tilt,0,0]) translate([0,-37,0]) children(); }
module neck() {
    difference() {
        union() {
            mirrored() translate([neck_x,0,0]) mirror([0,0,1]) rail(neck_y[0],neck_y[1]);
            on_tilt() mirrored() translate([neck_x,0,0]) rail(neck_y[0],neck_y[1]);
            hull() {
                box([-48,neck_y[0],0],[48,neck_y[1],1]);
                on_tilt() box([-48,neck_y[0],-1],[48,neck_y[1],0]);
            }
        }
        box([-24,neck_y[0]+px,-20],[24,100,60]);
        // One flat face to print on.
        box([-60,0,-20],[60,37-21*cos(tilt)+0.1,60]);
    }
}
