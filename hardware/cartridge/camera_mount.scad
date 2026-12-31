// Fit-tested seat, jaws and sliding keeper for Camera Module 3. Do not change without a new test print.
// Face-down frame: origin on the lens axis at the front face, X and Y across the board, Z rearward.
$fn = 48;
overlap = 0.02;

front_thickness = 4.8;
camera_lens_bore = 8.2;
camera_front_opening = 14; // flared for the view angle

camera_board_thickness = 1.12;
camera_pcb_front = front_thickness + 5.45;
camera_pcb_rear = camera_pcb_front + camera_board_thickness;
camera_hole_x = 10.5;
camera_hole_row = -0.10;

rail_close = -17.35;
rail_open = 15.65;
rail_face = 14.75;
rail_outer = 21.46;
rail_top = 14.0;
groove_y = 18.2;
groove_floor = 11.2;
groove_floor_half = 2.6;
groove_slope = 0.56;
key_clearance = 0.22; // per sloping face, measured in Y at a fixed Z
keeper_tip = -17.05;
keeper_handle = 17.65;
keeper_web_bottom = rail_top + 0.26;
keeper_top = 15.9;
keeper_capture_bottom = camera_pcb_rear + 0.33;
keeper_capture_y = 13.32;

function groove_half(z) = groove_floor_half - (z-groove_floor)*groove_slope;

module xyz_box(low, high) {
    translate(low) cube(high-low);
}

module along_x(x1, x2, yz_outline) {
    translate([x1,0,0]) rotate([90,0,90])
        linear_extrude(height=x2-x1) polygon(yz_outline);
}

module camera_lens_cutout() {
    flare_slope = (camera_front_opening-camera_lens_bore)/front_thickness;
    translate([0,0,-overlap])
        cylinder(d1=camera_front_opening+flare_slope*overlap,
                 d2=camera_lens_bore-flare_slope*overlap,
                 h=front_thickness+2*overlap);
}

module camera_pad(x, y, register=false) {
    // Standoffs touch the PCB mounting annuli and leave the lens barrel floating.
    translate([x,y,front_thickness-overlap])
        cylinder(d=3.25,h=camera_pcb_front-front_thickness+overlap);
    if (register) translate([x,y,camera_pcb_front-overlap]) {
        scale([x>0 ? 0.80 : 1,1,1]) {
            cylinder(d=1.54,h=0.90);
            translate([0,0,0.89]) cylinder(d1=1.54,d2=0.95,h=0.38);
        }
    }
}

module camera_slide_rail() {
    difference() {
        xyz_box([rail_close-0.6,rail_face,front_thickness-overlap],
                [rail_open,rail_outer,rail_top]);
        z_exit = rail_top+overlap;
        along_x(rail_close,rail_open+overlap,
            [[groove_y-groove_half(groove_floor),groove_floor],
             [groove_y+groove_half(groove_floor),groove_floor],
             [groove_y+groove_half(z_exit),z_exit],
             [groove_y-groove_half(z_exit),z_exit]]);
    }
    // The keeper spring clicks to the left of this island. Its short diagonal
    // is an entry ramp, and the square left end catches the keeper on withdrawal.
    translate([0,0,rail_top-overlap]) linear_extrude(height=1.73)
        polygon([[14.45,20.80],[15.02,20.80],[15.59,21.13],
                 [15.59,rail_outer-0.04],[14.45,rail_outer-0.04]]);
}

module camera_forehead_interface() {
    for (side=[-1,1]) {
        camera_pad(side*camera_hole_x,camera_hole_row,true);
        camera_pad(side*camera_hole_x,camera_hole_row+12.5);
        scale([side,1,1])
            xyz_box([12.87,5.8,front_thickness-overlap],[15.25,10.8,camera_pcb_rear+0.38]);
    }
    camera_slide_rail();
}

module camera_lower_jaw() {
    // A long arm in the build plane bends outward while the board seats vertically.
    xyz_box([12.76,-9.3,0],[14.05,5.92,13.40]);
    translate([0,-5.45,0]) rotate([90,0,0]) linear_extrude(height=2.85)
        polygon([[12.06,12.22],[12.83,11.45],[13.83,11.45],
                 [13.83,13.35],[12.90,13.35]]);
}

module camera_keeper() {
    tongue_bottom = 11.70;
    tongue_top = keeper_web_bottom+overlap;
    tongue_lower_half = groove_half(tongue_bottom)-key_clearance;
    tongue_upper_half = groove_half(tongue_top)-key_clearance;
    along_x(keeper_tip,keeper_handle,
        [[groove_y-tongue_lower_half,tongue_bottom],
         [groove_y+tongue_lower_half,tongue_bottom],
         [groove_y+tongue_upper_half,tongue_top],
         [groove_y-tongue_upper_half,tongue_top]]);
    xyz_box([keeper_tip,keeper_capture_y,keeper_web_bottom],
            [keeper_handle,19.03,keeper_top]);
    xyz_box([keeper_tip,keeper_capture_y,keeper_capture_bottom],
            [keeper_handle,14.42,keeper_web_bottom+overlap]);
    // Cantilever and tooth lie in the build plane. Squeeze toward the camera
    // tongue to release, then slide the keeper out toward its exposed right end.
    xyz_box([5.8,18.85,keeper_web_bottom],[7.8,20.56,keeper_top]);
    xyz_box([7.7,19.58,keeper_web_bottom],[keeper_handle,20.56,keeper_top]);
    translate([0,0,keeper_web_bottom]) linear_extrude(height=keeper_top-keeper_web_bottom)
        polygon([[12.22,20.42],[13.43,21.04],[14.18,21.04],[14.18,20.42]]);
}
