// The four cables, routed as they lie when she is assembled. Each part reports its length.
// Socket positions: Raspberry Pi's drawings, and photo measurements for the screen (about 3 mm).

ribbon_w = 16;
cord_d = 4.5;
ribbon_sockets = [48.6,54.9]; // along the Pi: screen, camera
pi_socket_z = pi_at.z-8.5;
usb_z = pi_at.z-29.1;
usb_x = pi_at.x+113;
power_x = pi_at.x+11.2;

function path_length(p,i=1) = i>=len(p) ? 0 : norm(p[i]-p[i-1])+path_length(p,i+1);
module report(name,p) { echo(str("length ",name," ",round(path_length(p)))); }
function arc(c,u,v,r,a1,a2) = [for(i=[0:8]) let(a=a1+(a2-a1)*i/8) c+r*(cos(a)*u+sin(a)*v)];

module cord(name,p) {
    report(name,p);
    for(i=[1:len(p)-1]) hull() for(q=[p[i-1],p[i]]) translate(q) rotate([7,11,13]) sphere(d=cord_d,$fn=14);
}
// Each stop is [position, direction across the ribbon, width there].
module ribbon(name,stops) {
    report(name,[for(s=stops) s[0]]);
    for(i=[1:len(stops)-1]) hull() for(s=[stops[i-1],stops[i]]) translate(s[0])
        multmatrix([[s[1].x,0,-s[1].z,0],[0,1,0,0],[s[1].z,0,s[1].x,0],[0,0,0,1]])
            cube([s[2],0.5,0.5],center=true);
}
across = [1,0,0];
upright = [0,0,1];
diagonal = [1,0,1]/sqrt(2);

// Leaves the side of the screen, wraps around the SD card end of the Pi, no folds.
module screen_ribbon() {
    x = pi_at.x+ribbon_sockets[0];
    head_frame() ribbon("screen_ribbon",[for(p=[
        [-59,11,59],[-62,11,59],[-65.5,12.5,59],[-67,16,59],[-67,41,61.5],[-65.5,44.5,62],[-62,46,62.5],
        [-50,46,pi_socket_z],[x-5,46,pi_socket_z],[x-1,44.5,pi_socket_z],[x,41.6,pi_socket_z]]) [p,upright,ribbon_w]]);
}
// Comes off the bottom of the camera, over the top of the Pi, and folds once.
module camera_ribbon() {
    x = pi_at.x+ribbon_sockets[1];
    head_frame() ribbon("camera_ribbon",concat(
        [for(p=[[0,12.9,95],[0,12.9,91],[0.3,14.5,87.5],[0.6,18,86],[3,45,86],[4.5,51,84.5],[5,53,81],
                [6,53,pi_socket_z+8]]) [p,across,ribbon_w]],
        [[[6,53,pi_socket_z],diagonal,ribbon_w*sqrt(2)]],
        [for(p=[[-2,53,pi_socket_z],[-5.5,51.5,pi_socket_z],[x,48,pi_socket_z],[x,41.6,pi_socket_z]]) [p,upright,ribbon_w]]));
}

module speaker_cable_head() {
    r = 12;
    head_frame() cord("speaker_cable_head",concat(
        arc([usb_x+2.6,45+r,usb_z],[0,-1,0],[1,0,0],r,0,180),[[30,69,usb_z-2],[18,67,usb_z-14],[15,59,12],[15,50,0]]));
}
module speaker_cable_body() {
    cord("speaker_cable_body",[[15,41,160],[14,44,148],[8,55,140],[0,57,133],[0,53,129.8]]);
}
module power_cable_head() {
    r = 16;
    z = pi_at.z+26;
    head_frame() cord("power_cable_head",concat(
        arc([power_x,38.9+r,z],[0,-1,0],[0,0,1],r,0,180),[[-44,71,34],[-26,71,16.5],[-17,60,10.5],[-15,50,0]]));
}
module power_cable_body() {
    y = shell_d-5;
    cord("power_cable_body",[[-15,41,160],[-12,50,150],[-8,57,138],[-2,y,70],[2.4,y,47],[2.4,y,41],[-2.4,y,33],[-2.4,y,27],[2.4,y,19],[2.4,y,13],
        [0,y,8],[0,y+3,2.9],[0,body_d+8,2.9]]);
}
