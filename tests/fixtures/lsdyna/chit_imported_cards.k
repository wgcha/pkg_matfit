$ ---- imported package cards (renumbered from source) ----
*SECTION_SOLID_TITLE
pkg_solid_elform1
   9000002         1         0
*SECTION_SOLID_TITLE
pkg_solid_elform2
   9000003         2         0
*HOURGLASS
   9000301         6       0.1
*MAT_ELASTIC_TITLE
solder
$#     mid        ro         e        pr
   9000201   7.4e-09     4e+04      0.35
*MAT_RIGID_TITLE
passive_rigid
$#     mid        ro         e        pr
   9000202   3.9e-09     2e+05      0.25
         0         0         0
         0         0         0         0         0         0
*MAT_ELASTIC_TITLE
substrate
$#     mid        ro         e        pr
   9000203     2e-09   2.5e+04       0.3
*MAT_ELASTIC_TITLE
rdl
$#     mid        ro         e        pr
   9000204   2.2e-09     3e+04       0.3
*MAT_ELASTIC_TITLE
dram
$#     mid        ro         e        pr
   9000205  2.33e-09   1.2e+05      0.28
*MAT_ELASTIC_TITLE
copper
$#     mid        ro         e        pr
   9000206   8.9e-09   1.1e+05      0.34
*SET_PART_LIST_TITLE
balls_passives
   9000202
   9000001   9000002
*SET_PART_LIST_TITLE
substrate
   9000203
   9000003
*SET_PART_LIST_TITLE
rdl_top
   9000204
   9000006
*SET_PART_LIST_TITLE
dram
   9000205
   9000007
*SET_PART_LIST_TITLE
heat_block
   9000206
   9000008
*SET_NODE_LIST
   9000201
  90001043  90001044  90001045  90001046
*CONTACT_TIED_SURFACE_TO_SURFACE_ID
$#     cid title
      9005balls_to_substrate
$#    ssid      msid     sstyp     mstyp
   9000202   9000203         2         2
$#      fs        fd
         0         0
$#     sfs       sfm
         1         1
*CONTACT_TIED_SURFACE_TO_SURFACE_ID
$#     cid title
      9006dram_to_rdl
$#    ssid      msid     sstyp     mstyp
   9000205   9000204         2         2
$#      fs        fd
         0         0
$#     sfs       sfm
         1         1
*CONTACT_TIED_SURFACE_TO_SURFACE_ID
$#     cid title
      9007heat_to_dram
$#    ssid      msid     sstyp     mstyp
   9000206   9000205         2         2
$#      fs        fd
         0         0
$#     sfs       sfm
         1         1
*END
