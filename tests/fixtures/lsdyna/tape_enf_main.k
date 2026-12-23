*KEYWORD
*TITLE
matfit tape enf
$# units: ton-mm-s-N-MPa
*CONTROL_TERMINATION
$#  endtim    endcyc     dtmin    endeng    endmas
0.02165577         0       0.0       0.0       0.0
*CONTROL_TIMESTEP
$#  dtinit    tssfac      isdo    tslimt     dt2ms      lctm     erode     ms1st
       0.0       0.9         0       0.0       0.0         0         0         0
*CONTROL_ENERGY
$#    hgen      rwen    slnten     rylen
         2         2         2         2
*DATABASE_GLSTAT
$#      dt    binary      lcur     ioopt
2.16558e-5         3         0         1
*DATABASE_RCFORC
$#      dt    binary      lcur     ioopt
2.16558e-5         3         0         1
*DATABASE_NODOUT
$#      dt    binary      lcur     ioopt
2.16558e-5         3         0         1
*DATABASE_HISTORY_NODE
$#     id1       id2       id3       id4       id5       id6       id7       id8
      6789
*DATABASE_BINARY_D3PLOT
$#      dt      lcdt      beam     npltc    psetid
0.00054139         0         0         0         0
*DEFINE_CURVE
$#    lcid      sidr       sfa       sfo      offa      offo    dattyp
         1         0       1.0       1.0       0.0       0.0         0
$#                a1                  o1
                 0.0                 0.0
        0.0002165577          0.02447174
        0.0004331154           0.0954915
        0.0006496731           0.2061074
        0.0008662308           0.3454915
         0.001082788                 0.5
         0.001299346           0.6545085
         0.001515904           0.7938926
         0.001732462           0.9045085
         0.001949019           0.9755283
         0.002165577                 1.0
          0.02165577                 1.0
*BOUNDARY_PRESCRIBED_MOTION_RIGID
$#     pid       dof       vad      lcid        sf
       103         3         0         1 -92.35414
*INCLUDE
model.k
*INCLUDE
material.k
*END
