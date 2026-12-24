*KEYWORD
$ matfit tape impact model: generated parts (recipe only)
*NODE
$#   nid               x               y               z      tc      rc
90000001          -10.01        10.00273         8.39727       0       0
90000002          -10.01        10.00273        10.39727       0       0
90000003          -10.01        10.00273        12.39727       0       0
$ ... 29157 lines ...
90029161            24.8        32.27263        32.05334       0       0
*ELEMENT_SOLID
$#   eid     pid      n1      n2      n3      n4      n5      n6      n7      n8
90000001 90000019000000190000032900000339000000290000187900002189000021990000188
90000002 90000019000000290000033900000349000000390000188900002199000022090000189
90000003 90000019000000390000034900000359000000490000189900002209000022190000190
$ ... 23416 lines ...
90023420 90000069002836090028424900283619002829790029097900291619002909890029034
*SECTION_SOLID
$#   secid    elform       aet
   9000001         1         0
   9000002        19         0
*HOURGLASS
$#    hgid       ihq        qm       ibq        q1        q2    qb/vdc        qw
   9000101         6       1.0         0       1.5      0.06       0.1       0.1
*PART
$# title
support_left
$#     pid     secid       mid     eosid      hgid      grav    adpopt      tmid
   9000001   9000001   9000101         0         0         0         0         0
$# title
support_right
$#     pid     secid       mid     eosid      hgid      grav    adpopt      tmid
   9000002   9000001   9000102         0         0         0         0         0
$# title
jig_plate
$#     pid     secid       mid     eosid      hgid      grav    adpopt      tmid
   9000003   9000001   9000103         0   9000101         0         0         0
$# title
panel
$#     pid     secid       mid     eosid      hgid      grav    adpopt      tmid
   9000004   9000001   9000001         0   9000101         0         0         0
$# title
tape
$#     pid     secid       mid     eosid      hgid      grav    adpopt      tmid
   9000005   9000002   9000002         0         0         0         0         0
$# title
tip
$#     pid     secid       mid     eosid      hgid      grav    adpopt      tmid
   9000006   9000001   9000104         0         0         0         0         0
*MAT_ELASTIC_TITLE
matfit_support_left
$#     mid        ro         e        pr        da        db         k
   9000101   7.85e-9  210000.0       0.3       0.0       0.0       0.0
*MAT_ELASTIC_TITLE
matfit_support_right
$#     mid        ro         e        pr        da        db         k
   9000102   7.85e-9  210000.0       0.3       0.0       0.0       0.0
*MAT_ELASTIC_TITLE
matfit_jig_plate
$#     mid        ro         e        pr        da        db         k
   9000103   7.85e-9  210000.0       0.3       0.0       0.0       0.0
*SET_PART_LIST
$# rig_mount
$#     sid       da1       da2       da3       da4    solver
   9000009       0.0       0.0       0.0       0.0
$#    pid1      pid2      pid3      pid4      pid5      pid6      pid7      pid8
     10011
*SET_SEGMENT
$# support_bottom
$#     sid       da1       da2       da3       da4    solver
   9000001       0.0       0.0       0.0       0.0
$#      n1        n2        n3        n4
  90000001  90000002  90000033  90000032
  90000002  90000003  90000034  90000033
  90000003  90000004  90000035  90000034
$ ... 296 lines ...
  90001828  90001829  90001860  90001859
*SET_SEGMENT
$# support_top
$#     sid       da1       da2       da3       da4    solver
   9000002       0.0       0.0       0.0       0.0
$#      n1        n2        n3        n4
  90001489  90001520  90001521  90001490
  90001490  90001521  90001522  90001491
  90001491  90001522  90001523  90001492
$ ... 296 lines ...
  90003316  90003347  90003348  90003317
*SET_SEGMENT
$# plate_seat
$#     sid       da1       da2       da3       da4    solver
   9000003       0.0       0.0       0.0       0.0
$#      n1        n2        n3        n4
  90003829  90003878  90003879  90003830
  90003830  90003879  90003880  90003831
  90003831  90003880  90003881  90003832
$ ... 668 lines ...
  90005338  90005387  90005388  90005339
*SET_SEGMENT
$# plate_bottom
$#     sid       da1       da2       da3       da4    solver
   9000004       0.0       0.0       0.0       0.0
$#      n1        n2        n3        n4
  90003829  90003878  90003879  90003830
  90003830  90003879  90003880  90003831
  90003831  90003880  90003881  90003832
$ ... 2220 lines ...
  90011828  90011749  90011669  90011748
*SET_SEGMENT
$# panel_top
$#     sid       da1       da2       da3       da4    solver
   9000005       0.0       0.0       0.0       0.0
$#      n1        n2        n3        n4
  90015672  90015673  90015704  90015703
  90015673  90015674  90015705  90015704
  90015674  90015675  90015706  90015705
$ ... 896 lines ...
  90016600  90016601  90016632  90016631
*SET_SEGMENT
$# tip_front
$#     sid       da1       da2       da3       da4    solver
   9000006       0.0       0.0       0.0       0.0
$#      n1        n2        n3        n4
  90016650  90016651  90016634  90016633
  90016651  90016652  90016635  90016634
  90016652  90016653  90016636  90016635
$ ... 700 lines ...
  90017242  90017306  90017369  90017305
*SET_PART_LIST
$# sensor_section
$#     sid       da1       da2       da3       da4    solver
   9000010       0.0       0.0       0.0       0.0
$#    pid1      pid2      pid3      pid4      pid5      pid6      pid7      pid8
   6534840
*DATABASE_CROSS_SECTION_PLANE_ID
$#    csid  title
         1matfit_sensor_section
$#    psid       xct       yct       zct       xch       ych       zch
   9000010    -37.13   39.9987   40.2672    -36.13   39.9987   40.2672
$#    xhev      yhev      zhev      lenl      lenm        id     itype
    -37.13   41.9987   43.2672       0.0       0.0         0         0
*DATABASE_HISTORY_NODE
$#     id1       id2       id3       id4       id5       id6       id7       id8
  90028569  90016140  90003586  90016164  90003591  90015780  90003421  90016524
  90003756
*CONTACT_TIED_SURFACE_TO_SURFACE_ID
$#     cid  title
      9001matfit_support_mount
$#    ssid      msid     sstyp     mstyp    sboxid    mboxid       spr       mpr
   9000001   9000009         0         2         0         0         0         0
$#      fs        fd        dc        vc       vdc    penchk        bt        dt
       0.0       0.0       0.0       0.0       0.0         0       0.0       0.0
$#     sfs       sfm       sst       mst      sfst      sfmt       fsf       vsf
       1.0       1.0       0.0       0.0       1.0       1.0       1.0       1.0
*CONTACT_AUTOMATIC_SURFACE_TO_SURFACE_ID
$#     cid  title
      9002matfit_plate_support
$#    ssid      msid     sstyp     mstyp    sboxid    mboxid       spr       mpr
   9000003   9000002         0         0         0         0         0         0
$#      fs        fd        dc        vc       vdc    penchk        bt        dt
       0.2       0.1       0.5       0.0       0.0         0       0.0       0.0
$#     sfs       sfm       sst       mst      sfst      sfmt       fsf       vsf
       1.0       1.0       0.0       0.0       1.0       1.0       1.0       1.0
*CONTACT_AUTOMATIC_SURFACE_TO_SURFACE_ID
$#     cid  title
      9003matfit_tip_target
$#    ssid      msid     sstyp     mstyp    sboxid    mboxid       spr       mpr
   9000006   9000005         0         0         0         0         0         0
$#      fs        fd        dc        vc       vdc    penchk        bt        dt
       0.2       0.1       0.5       0.0       0.0         0       0.0       0.0
$#     sfs       sfm       sst       mst      sfst      sfmt       fsf       vsf
       1.0       1.0       0.0       0.0       1.0       1.0       1.0       1.0
*CONTACT_AUTOMATIC_SURFACE_TO_SURFACE_ID
$#     cid  title
      9004matfit_panel_plate
$#    ssid      msid     sstyp     mstyp    sboxid    mboxid       spr       mpr
   9000005   9000004         0         0         0         0         0         0
$#      fs        fd        dc        vc       vdc    penchk        bt        dt
       0.2       0.1       0.5       0.0       0.0         0       0.0       0.0
$#     sfs       sfm       sst       mst      sfst      sfmt       fsf       vsf
       1.0       1.0       0.0       0.0       1.0       1.0       1.0       1.0
*END
$ sha256 1de3e4e87c503c6bbfb790f46b07075f5b3584c511476ab67fab884c74541808
