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

    item def Water;
    item def Steam;

    part def Heater;
    part def Tank {
        @Mark { level = Level::low; }
    }
    part def Kettle {
        doc /* Heats water. */
        part <'H1'> heater : Heater {
            @Mark { level = Level::high; note = "hot"; }
        }
        part <'T1'> tank : Tank;
        connection pipe connect heater to tank;
    }

    action def Fill {
        in item water : Water;
        out item full : Water;
    }
    action def Boil {
        in item water : Water;
        out item steam : Steam;
    }
    action def <'M1'> MakeTea {
        in item water : Water;
        out item steam : Steam;
        action fill : Fill;
        action boil : Boil;
        bind fill.water = water;
        flow fill.full to boil.water;
        first fill then boil;
        bind steam = boil.steam;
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
}
