// Fit-tested tray and keeper for a Raspberry Pi 5. Do not change without a new test print.
// XY is the board with USB to the right and the power edge at Y = 0, Z is out of the component side.
// Hook the power edge under the two shoes, tip the board onto its pads, then press the keeper in.
pcb_size = [85, 56, 1.6];
mount_x = [3.5, 61.5];
mount_y = [3.5, 52.5];
lower_shoe_x = [2.55, 61.5]; // The left shoe leaves room for the USB-C plug housing.
support_height = 5.6;
rail_thickness = 2.8;
pcb_lift_clearance = 0.4;
keeper_slide_clearance = 0.25; // Per side. The right socket has another 0.30 in X.
keeper_drag = 0.08; // Light drag on one stem only. Set to 0 for freer movement.

keeper_height = 3.0;
keeper_z = support_height + pcb_size[2] + pcb_lift_clearance;
socket_y = 60.25;
stem_width = 4.65;
stem_depth = 2.75;
stem_length = 5.4;
mount_bore = 6.5;
mount_ears = [[-7.5, 59.4], [73.5, 59.4]];
eps = 0.02;
$fn = 40;

module round_bar(a, b, diameter, height, z=0) {
    hull() for (p = [a, b])
        translate([p.x, p.y, z]) cylinder(d=diameter, h=height);
}

module centered_box(p, width, depth, bottom, height) {
    translate([p.x-width/2, p.y-depth/2, bottom]) cube([width, depth, height]);
}

module board_pad(x, y) {
    translate([x, y, rail_thickness-eps])
        cylinder(d=5.8, h=support_height-rail_thickness+eps);
}

module board_locators() {
    // The short pins enter two nominal 2.7 mm holes loosely under the upper keeper.
    for (i = [0, 1])
        translate([mount_x[i], mount_y[1], support_height-eps])
            cylinder(d1=(i == 0 ? 2.18 : 1.95), d2=1.65, h=0.79);
}

module lower_shoe(x) {
    // The lead-in grows inward at 45 degrees. Its tip catches only the PCB edge.
    // Face openings directly below these stations remain clear between the shoes.
    translate([x-2.5, 0, 0]) rotate([90, 0, 90])
        linear_extrude(5)
            polygon([[-3.35, 0], [-0.40, 0], [-0.40, 7.22],
                     [0.80, 8.42], [0.80, 9.15], [-3.35, 9.15]]);
}

module keeper_socket(x, extra_width) {
    mouth_width = stem_width + 2*keeper_slide_clearance + extra_width;
    mouth_depth = stem_depth + 2*keeper_slide_clearance;
    p = [x, socket_y];
    difference() {
        centered_box(p, 9, 7.1, 0, keeper_z);
        centered_box(p, mouth_width, mouth_depth, -eps, keeper_z+2*eps);
        hull() {
            centered_box(p, mouth_width, mouth_depth, keeper_z-0.55, eps);
            centered_box(p, mouth_width+1.06, mouth_depth+1.06, keeper_z, eps);
        }
    }
}

module tray() {
    difference() {
        union() {
            // The open frame clears the solder side, headers, card slot, and plug stack.
            round_bar([mount_x[0], 8], [mount_x[1], 8], 7.5, rail_thickness);
            round_bar([mount_x[0], 48], [mount_x[1], 48], 7.5, rail_thickness);
            for (x = mount_x) {
                round_bar([x, 3.5], [x, 52.5], 7.5, rail_thickness);
                round_bar([x, 49], [x, 56.9], 7.5, rail_thickness);
                for (y = mount_y) board_pad(x, y);
            }
            for (i = [0, 1]) {
                round_bar([lower_shoe_x[i], -1.5], [mount_x[i], 4], 3.4, rail_thickness);
                lower_shoe(lower_shoe_x[i]);
            }
            board_locators();
            round_bar(mount_ears[0], mount_ears[1], 9.3, rail_thickness);
            keeper_socket(mount_x[0], 0);
            keeper_socket(mount_x[1], 0.6);
        }
        for (p = mount_ears)
            translate([p.x, p.y, -eps]) cylinder(d=mount_bore, h=rail_thickness+2*eps);

        // Open the socket bores through their connecting crossbar as well.
        for (i = [0, 1])
            centered_box([mount_x[i], socket_y], stem_width+2*keeper_slide_clearance+0.6*i,
                         stem_depth+2*keeper_slide_clearance, -eps, rail_thickness+2*eps);
    }
}

module keeper_stem(x, drag=0) {
    p = [x, socket_y];
    centered_box(p, stem_width, stem_depth, keeper_z-stem_length+0.7, stem_length-0.7+eps);
    hull() {
        centered_box(p, stem_width-1.0, stem_depth-0.9, keeper_z-stem_length, eps);
        centered_box(p, stem_width, stem_depth, keeper_z-stem_length+0.70, eps);
    }
    if (drag > 0) {
        // A tapered ridge adds light drag deep in one socket while the other stem floats.
        ridge_y = socket_y + stem_depth/2 + keeper_slide_clearance + drag;
        hull() {
            centered_box([x, socket_y+stem_depth/2-0.05], 2.0, 0.12, keeper_z-4.7, 2.10);
            centered_box([x, ridge_y-0.04], 1.35, 0.08, keeper_z-3.80, 0.45);
        }
    }
}

module keeper_installed() {
    round_bar([mount_x[0], socket_y], [mount_x[1], socket_y], 7.0, keeper_height, keeper_z);
    for (i = [0, 1]) {
        x = mount_x[i];
        round_bar([x, mount_y[1]], [x, socket_y-0.7], 5.0, keeper_height, keeper_z);
        keeper_stem(x, i == 0 ? keeper_drag : 0);
    }
}

module board_reference() {
    difference() {
        translate([0, 0, support_height]) cube(pcb_size);
        for (x = mount_x, y = mount_y)
            translate([x, y, support_height-eps]) cylinder(d=2.7, h=pcb_size[2]+2*eps);
    }
}
