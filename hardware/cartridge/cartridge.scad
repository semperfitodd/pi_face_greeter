// Freyja: an 8-bit desk robot whose parts slide in from the back. Pick a part to export.
include <params.scad>
include <body.scad>
include <head.scad>
include <hardware.scad>
include <cables.scad>
include <fit_test.scad>

part = "assembled";

module part_by_name(n) {
    if(n=="torso") torso();
    else if(n=="fit_body") fit_body();
    else if(n=="fit_door") fit_door();
    else if(n=="fit_head") fit_head();
    else if(n=="fit_back") fit_back();
    else if(n=="fit_neck") fit_neck();
    else if(n=="fit_pin") fit_pin();
    else if(n=="torso_letters") torso_letters();
    else if(n=="body_door") body_door();
    else if(n=="door_letters") door_letters();
    else if(n=="slide_bolts") mirrored() slide_bolt();
    else if(n=="arms") mirrored() arm();
    else if(n=="hands") mirrored() hand();
    else if(n=="legs") legs();
    else if(n=="neck") neck();
    else if(n=="head_shell") head_shell();
    else if(n=="visor") visor();
    else if(n=="head_back") head_back();
    else if(n=="antenna") antenna();
    else if(n=="ears") mirrored() ear();
    else if(n=="screen_cartridge") screen_cartridge();
    else if(n=="pi_cartridge") pi_cartridge();
    else if(n=="pi_keeper") pi_keeper();
    else if(n=="camera_keeper") camera_keeper_part();
    else if(n=="speaker") speaker();
    else if(n=="speaker_marks") speaker_marks();
    else if(n=="speaker_plug") speaker_plug();
    else if(n=="screen_module") screen_module();
    else if(n=="screen_face") screen_face();
    else if(n=="camera") camera();
    else if(n=="pi_board") pi_board();
    else if(n=="pi_plugs") pi_plugs();
    else if(n=="ai_board") ai_board();
    else if(n=="screen_ribbon") screen_ribbon();
    else if(n=="camera_ribbon") camera_ribbon();
    else if(n=="speaker_cable_head") speaker_cable_head();
    else if(n=="speaker_cable_body") speaker_cable_body();
    else if(n=="power_cable_head") power_cable_head();
    else if(n=="power_cable_body") power_cable_body();
    else assert(false,str("Unknown part: ",n));
}

module assembled() {
    translate([0,0,leg_h]) {
        for(n=["legs","torso","torso_letters","body_door","door_letters","slide_bolts","arms","hands","speaker",
               "speaker_marks","speaker_plug","speaker_cable_body","power_cable_body"]) part_by_name(n);
        translate([0,0,body_h]) {
            neck();
            on_tilt() for(n=["head_shell","visor","head_back","antenna","ears","screen_module","screen_face","camera",
                             "camera_keeper","screen_cartridge","pi_cartridge","pi_keeper","pi_board","pi_plugs",
                             "screen_ribbon","camera_ribbon","speaker_cable_head","power_cable_head"]) part_by_name(n);
        }
    }
}

if(part=="assembled") assembled(); else part_by_name(part);
