// A tiny model for PrettyView's tests: one of each construct the renderer draws.
package Tiny {
    private import ScalarValues::*;
    private import StandardViewDefinitions::*;
    private import Views::*;

    enum def Level {
        enum low;
        enum high;
    }
    metadata def Mark {
        attribute level : Level;
        attribute note : String [0..1];
    }

    attribute maxPower : Real = 2.2;  // stands for a value generated from a config file

    item def Water;
    item def Steam;

    part def Heater {
        attribute power : Real;
        attribute label : String;
    }
    part def Tank {
        @Mark { level = Level::low; }
    }
    part def Tap {
        item water : Water;
    }
    part def ElectricKettle :> Kettle;
    part def Kettle {
        doc /* Heats water. */
        part <'H1'> heater : Heater {
            @Mark { level = Level::high; note = "hot"; }
            attribute :>> power = maxPower;
            attribute :>> label = "0123456789abcdef0123456789abcdef01234567";
        }
        part <'T1'> tank : Tank;
        connection pipe connect heater to tank;
    }

    action def Fill {
        in item water : Water;
        out item full : Water;
    }
    action def Boil {
        attribute minutes : Integer;
        in item water : Water;
        out item steam : Steam;
    }
    action def <'M1'> MakeTea {
        in item water : Water;
        out item steam : Steam;
        attribute a : Boolean;
        attribute b : Boolean;
        first start;
        then decide full;
            if a and not b then fill;
            else boil;
        action fill : Fill;
        action boil : Boil {
            attribute :>> minutes = 4;
            action heat;
            action wait;
            first heat then wait;
        }
        bind fill.water = water;
        flow fill.full to boil.water;
        first fill then boil;
        bind steam = boil.steam;
        first boil then serve;
        fork serve;
            then pour;
            then steep;
        action pour;
        action steep;
        first pour then served;
        first steep then served;
        join served;
        then done;
    }

    view kettleStructure : GeneralView {
        expose Tiny::**;
        filter @SysML::PartUsage or @SysML::PartDefinition;
    }
    view kettleParts : InterconnectionView {
        expose Tiny::Kettle::**;
        render asInterconnectionDiagram;
    }
    view tea : ActionFlowView {
        expose Tiny::MakeTea;
    }
    view teaDetail : ActionFlowView {
        expose Tiny::MakeTea::**;
    }
    part def Kitchen {
        part tap : Tap;
        part kettle : Kettle;
        connection supply connect tap to kettle;
    }
    // As the public SysML v2 examples write it: an action usage as the diagram's root, a
    // succession flow, and a flow into a fork's own parameter (not drawable: reported).
    action brew {
        action heat { out hot : Water; }
        action pour { in hot : Water; }
        succession flow heat.hot to pour.hot;
    }
    action split {
        action make { out w : Water; }
        fork f { in w : Water; }
        flow make.w to f.w;
    }
    view brewing : ActionFlowView {
        expose Tiny::brew::**;
    }
    view splitting : ActionFlowView {
        expose Tiny::split::**;
    }
    view kitchen : InterconnectionView {
        expose Tiny::Kitchen::tap;
        expose Tiny::Kitchen::kettle;
        render asInterconnectionDiagram;
    }
}
