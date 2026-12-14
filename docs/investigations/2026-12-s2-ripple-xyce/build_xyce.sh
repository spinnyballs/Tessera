#!/bin/bash
set -ex
cd /opt/src
[ -d trilinos ] || git clone -q --depth 1 --branch trilinos-release-14-4-0 https://github.com/trilinos/Trilinos.git trilinos
mkdir -p /opt/build/tril && cd /opt/build/tril
cmake -C /opt/src/xyce/cmake/trilinos/trilinos-base.cmake \
  -DCMAKE_BUILD_TYPE=Release -DCMAKE_INSTALL_PREFIX=/opt/trilinos \
  -DAMD_INCLUDE_DIRS=/usr/include/suitesparse \
  -DTrilinos_ENABLE_TESTS=OFF -DTrilinos_ENABLE_EXAMPLES=OFF \
  /opt/src/trilinos
make -j4 install
mkdir -p /opt/build/xyce && cd /opt/build/xyce
cmake -DCMAKE_BUILD_TYPE=Release -DTrilinos_ROOT=/opt/trilinos -DCMAKE_INSTALL_PREFIX=/opt/xyce /opt/src/xyce
make -j4 install
/opt/xyce/bin/Xyce -v
echo XYCE_BUILD_DONE
